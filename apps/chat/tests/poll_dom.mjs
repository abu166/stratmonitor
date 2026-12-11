import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const payload = JSON.parse(await readFile(process.argv[2], "utf8"));
const source = await readFile("frontend/modules/event-chat.js", "utf8");
const { setupEventChat } = await import("data:text/javascript," + encodeURIComponent(source));

class Element {
    constructor(tag) {
        this.tagName = tag;
        this.children = [];
        this.textContent = "";
        this.dataset = {};
    }

    append(...children) {
        this.children.push(...children);
        for (const child of children) child.parent = this;
    }

    get firstElementChild() { return this.children[0]; }
    get lastElementChild() { return this.children.at(-1); }
    remove() { this.parent.children.splice(this.parent.children.indexOf(this), 1); }

    set innerHTML(value) {
        assert.fail(`Unexpected HTML insertion: ${value}`);
    }

    set outerHTML(value) {
        assert.fail(`Unexpected HTML replacement: ${value}`);
    }

    insertAdjacentHTML(...args) {
        assert.fail(`Unexpected HTML insertion: ${args}`);
    }
}

const list = new Element("ul");
let pending;
let visibility;
let fetches = 0;
const empty = { remove() { this.removed = true; } };
const config = { textContent: JSON.stringify({
    poll: "/events/1/chat/updates/", history: "/events/1/?tab=chat", size: 50,
}) };
const older = { hidden: true };
const elements = { "event-chat": list, "chat-poll-url": config, "event-chat-empty": empty, "event-chat-older": older };
globalThis.document = {
    getElementById: id => elements[id],
    createElement: tag => new Element(tag),
    addEventListener: (name, callback) => {
        assert.equal(name, "visibilitychange");
        visibility = callback;
    },
    hidden: true,
};
globalThis.window = {
    location: { href: "https://example.test/" },
    setTimeout: (callback, delay) => {
        assert(delay >= 12_000 && delay < 18_000);
        pending = callback;
        return 1;
    },
    clearTimeout: () => { pending = undefined; },
};
globalThis.fetch = async (url, options) => {
    assert.equal(options.method ?? "GET", "GET");
    const after = fetches === 0 ? "0" : payload.messages[0].id;
    assert.equal(url.searchParams.get("after"), after);
    fetches++;
    const body = fetches === 1 ? payload : {
        messages: Array.from({ length: 100 }, (_, i) => ({ ...payload.messages[0], id: String(1000 + i) })),
    };
    return { ok: true, json: async () => body };
};

setupEventChat();
assert.equal(pending, undefined);
document.hidden = false;
visibility();
await pending();
assert.equal(list.children.length, 1);
const [row] = list.children;
assert.equal(row.tagName, "li");
assert.deepEqual(row.children.map(child => child.tagName), ["p", "p"]);
assert.deepEqual(row.children.map(child => child.children), [[], []]);
assert.equal(row.children[0].textContent, `${payload.messages[0].author} · ${payload.messages[0].time}`);
assert.equal(row.children[1].textContent, payload.messages[0].body);
assert.equal(empty.removed, true);

document.hidden = true;
visibility();
assert.equal(pending, undefined);
assert.equal(fetches, 1);
document.hidden = false;
visibility();
await pending();
assert.equal(list.children.length, 50);
assert.equal(list.firstElementChild.dataset.messageId, "1050");
assert.equal(list.lastElementChild.dataset.messageId, "1099");
assert.equal(older.hidden, false);
assert.equal(new URL(older.href).searchParams.get("before"), "1050");
