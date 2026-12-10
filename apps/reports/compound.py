"""Read the allocation and directory tables of a legacy Office compound file."""

from struct import unpack_from

SIGNATURE = bytes.fromhex("D0 CF 11 E0 A1 B1 1A E1")
FREE = 0xFFFFFFFF
END = 0xFFFFFFFE
FAT = 0xFFFFFFFD
DIFAT = 0xFFFFFFFC
VBA_NAMES = {"macros", "vba", "_vba_project", "_vba_project_cur", "vbaproject", "dir", "project", "projectwm"}


class CompoundFile:
    def __init__(self, data):
        if len(data) < 512 or data[:8] != SIGNATURE or data[28:30] != b"\xfe\xff":
            raise ValueError
        major, _, shift, mini_shift = unpack_from("<4H", data, 26)
        if (major, shift) not in {(3, 9), (4, 12)} or mini_shift != 6:
            raise ValueError
        self.data = data
        self.sector_size = 1 << shift
        if len(data) % self.sector_size:
            raise ValueError
        self.sectors = len(data) // self.sector_size - 1
        directories, fats, directory, _, cutoff, self.mini_start, self.mini_count, difat, difats = unpack_from(
            "<9I", data, 40,
        )
        if cutoff != 4096 or not 0 < fats <= self.sectors or not 0 <= difats <= self.sectors:
            raise ValueError
        fat_ids = list(unpack_from("<109I", data, 76))
        difat_ids = set()
        for _ in range(difats):
            if difat in difat_ids:
                raise ValueError
            difat_ids.add(difat)
            entries = self._words(self._sector(difat))
            fat_ids.extend(entries[:-1])
            difat = entries[-1]
        fat_ids = [index for index in fat_ids if index != FREE]
        if (len(fat_ids) != fats or len(set(fat_ids)) != fats or len(fat_ids) > self.sectors
                or difat not in ({END, FREE} if not difats else {END})):
            raise ValueError
        self.fat = self._words(b"".join(self._sector(index) for index in fat_ids))
        if (len(self.fat) < self.sectors or any(self.fat[index] != FAT for index in fat_ids)
                or any(self.fat[index] != DIFAT for index in difat_ids)):
            raise ValueError
        raw = self._read_sectors(directory, directories if major == 4 else None)
        self.directory = self._directory(raw, major)
        if not self.directory or self.directory[0][1] != 5 or self.directory[0][0] != "root entry":
            raise ValueError

    @staticmethod
    def _directory(raw, major):
        entries = []
        for offset in range(0, len(raw), 128):
            length, kind = unpack_from("<HB", raw, offset + 64)
            if kind == 0:
                entries.append(None)
                continue
            if kind not in {1, 2, 5} or not 4 <= length <= 64 or length % 2:
                raise ValueError
            end = offset + length - 2
            if raw[end:end + 2] != b"\0\0":
                raise ValueError
            name = raw[offset:end].decode("utf-16-le").casefold()
            if not name or "\0" in name or name.lstrip("\x01\x05") in VBA_NAMES:
                raise ValueError
            left, right, child = unpack_from("<3I", raw, offset + 68)
            start, size = unpack_from("<IQ", raw, offset + 116)
            entries.append((name, kind, left, right, child, start, size if major == 4 else size & FREE))
        return entries

    @staticmethod
    def _words(data):
        return unpack_from(f"<{len(data) // 4}I", data)

    def _sector(self, index):
        if not 0 <= index < self.sectors:
            raise ValueError
        start = (index + 1) * self.sector_size
        return self.data[start:start + self.sector_size]

    @staticmethod
    def _chain(table, start, limit, expected=None):
        chain, seen = [], set()
        while start != END:
            if start >= limit or start in seen or (expected is not None and len(chain) >= expected):
                raise ValueError
            chain.append(start)
            seen.add(start)
            start = table[start]
        if expected is not None and len(chain) != expected:
            raise ValueError
        return chain

    def _read_sectors(self, start, count):
        return b"".join(self._sector(index) for index in self._chain(self.fat, start, self.sectors, count))

    def _stream(self, start, size):
        if not 0 < size <= len(self.data):
            raise ValueError
        if size >= 4096:
            count = (size + self.sector_size - 1) // self.sector_size
            return self._read_sectors(start, count)[:size]
        root_start, root_size = self.directory[0][-2:]
        if not 0 < root_size <= len(self.data) or not self.mini_count:
            raise ValueError
        mini_fat = self._words(self._read_sectors(self.mini_start, self.mini_count))
        root = self._read_sectors(root_start, (root_size + self.sector_size - 1) // self.sector_size)[:root_size]
        chain = self._chain(mini_fat, start, min(len(mini_fat), root_size // 64), (size + 63) // 64)
        return b"".join(root[index * 64:(index + 1) * 64] for index in chain)[:size]

    def office_stream(self, extension):
        pending = [self.directory[0][4]]
        seen, streams = set(), {}
        while pending:
            index = pending.pop()
            if index == FREE:
                continue
            if not 0 < index < len(self.directory) or index in seen or self.directory[index] is None:
                raise ValueError
            seen.add(index)
            name, kind, left, right, _, start, size = self.directory[index]
            if kind not in {1, 2} or name in streams:
                raise ValueError
            pending.extend((left, right))
            if kind == 2:
                streams[name] = (start, size)
        word = streams.get("worddocument")
        excel = streams.get("workbook") or streams.get("book")
        if extension == "doc" and word and not excel:
            return self._valid_document(word, streams)
        if extension == "xls" and excel and not word:
            return self._valid_workbook(self._stream(*excel))
        return False

    def _valid_document(self, word, streams):
        document = self._stream(*word)
        if len(document) < 32:
            return False
        identifier, version = unpack_from("<2H", document)
        flags, = unpack_from("<H", document, 10)
        if flags & 0x0100:
            return False
        if identifier == 0xA5DC and 0 < version < 0x00C1:
            return True
        if identifier != 0xA5EC or version < 0x00C1:
            return False
        table = streams.get("1table" if flags & 0x0200 else "0table")
        return bool(table and self._stream(*table))

    @staticmethod
    def _valid_workbook(workbook):
        if len(workbook) < 8:
            return False
        record, length, _, kind = unpack_from("<4H", workbook)
        if record not in {0x0009, 0x0209, 0x0409, 0x0809} or length < 4 or kind != 5:
            return False
        offset = 4 + length
        while offset + 4 <= len(workbook):
            record, length = unpack_from("<2H", workbook, offset)
            start, end = offset + 4, offset + 4 + length
            if end > len(workbook):
                return False
            if record == 0x002F:  # Password-encrypted BIFF data.
                return False
            if record == 0x0085 and (length < 6 or workbook[start + 5] in {1, 6}):
                # BOUNDSHEET is a macro sheet or an embedded VB module.
                return False
            if record == 0x000A:
                return length == 0
            offset = end
        return False
