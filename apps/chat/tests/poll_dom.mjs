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
    }

    append(...children) {
        this.children.push(...children);
    }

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
const pending = [];
const empty = { remove() { this.removed = true; } };
const config = { textContent: '"/events/1/chat/updates/"' };
const elements = { "event-chat": list, "chat-poll-url": config, "event-chat-empty": empty };
globalThis.document = { getElementById: id => elements[id], createElement: tag => new Element(tag) };
globalThis.window = { location: { href: "https://example.test/" }, setTimeout: callback => pending.push(callback) };
globalThis.fetch = async (url, options) => {
    assert.equal(options.method ?? "GET", "GET");
    assert.equal(url.searchParams.get("after"), "0");
    return { ok: true, json: async () => payload };
};

setupEventChat();
assert.equal(pending.length, 1);
await pending.shift()();
assert.equal(list.children.length, 1);
const [row] = list.children;
assert.equal(row.tagName, "li");
assert.deepEqual(row.children.map(child => child.tagName), ["p", "p"]);
assert.deepEqual(row.children.map(child => child.children), [[], []]);
assert.equal(row.children[0].textContent, `${payload.messages[0].author} · ${payload.messages[0].time}`);
assert.equal(row.children[1].textContent, payload.messages[0].body);
assert.equal(empty.removed, true);
