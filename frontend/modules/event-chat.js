export function setupEventChat() {
    const list = document.getElementById("event-chat");
    const config = document.getElementById("chat-poll-url");
    if (!list || !config) return;

    const { poll: endpoint, history, size } = JSON.parse(config.textContent);
    const url = new URL(endpoint, window.location.href);
    const older = document.getElementById("event-chat-older");
    let after = list.lastElementChild?.dataset.messageId ?? "0";
    let timer;
    let fetching = false;
    let stopped = false;

    function schedule() {
        window.clearTimeout(timer);
        if (!document.hidden && !fetching && !stopped) {
            timer = window.setTimeout(poll, 12_000 + Math.random() * 6_000);
        }
    }

    function append(messages) {
        for (const message of messages.slice(-size)) {
            const row = document.createElement("li");
            row.className = "py-3";
            row.dataset.messageId = message.id;
            const meta = document.createElement("p");
            meta.className = "muted";
            meta.textContent = `${message.author} · ${message.time}`;
            const body = document.createElement("p");
            body.className = "whitespace-pre-line wrap-anywhere";
            body.textContent = message.body;
            row.append(meta, body);
            list.append(row);
            after = message.id;
        }
        if (messages.length) document.getElementById("event-chat-empty")?.remove();
        if (messages.length > size || list.children.length > size) {
            while (list.children.length > size) list.firstElementChild.remove();
            const cursor = new URL(history, window.location.href);
            cursor.searchParams.set("before", list.firstElementChild.dataset.messageId);
            older.href = cursor.href;
            older.hidden = false;
        }
    }

    async function poll() {
        if (document.hidden || stopped) return;
        fetching = true;
        try {
            url.searchParams.set("after", after);
            const response = await fetch(url, { headers: { Accept: "application/json" }, cache: "no-store" });
            stopped = response.redirected || response.status === 403 || response.status === 404;
            if (!stopped && response.ok) {
                const { messages } = await response.json();
                append(messages);
            }
        } catch {
            // Retry after transient network failures.
        } finally {
            fetching = false;
            schedule();
        }
    }

    document.addEventListener("visibilitychange", schedule);
    schedule();
}
