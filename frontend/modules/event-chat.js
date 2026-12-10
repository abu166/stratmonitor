export function setupEventChat() {
    const list = document.getElementById("event-chat");
    const config = document.getElementById("chat-poll-url");
    if (!list || !config) return;

    const url = new URL(JSON.parse(config.textContent), window.location.href);
    let after = list.lastElementChild?.dataset.messageId ?? "0";

    async function poll() {
        try {
            url.searchParams.set("after", after);
            const response = await fetch(url, { headers: { Accept: "application/json" }, cache: "no-store" });
            if (response.redirected || response.status === 403 || response.status === 404) return;
            if (response.ok) {
                const { messages } = await response.json();
                for (const message of messages) {
                    const row = document.createElement("li");
                    row.className = "py-3";
                    const meta = document.createElement("p");
                    meta.className = "muted";
                    meta.textContent = `${message.author} · ${message.time}`;
                    const body = document.createElement("p");
                    body.className = "whitespace-pre-line wrap-anywhere";
                    body.textContent = message.body;
                    row.append(meta, body);
                    list.append(row);
                    after = String(message.id);
                }
                if (messages.length) document.getElementById("event-chat-empty")?.remove();
            }
        } catch {
            // Retry after transient network failures.
        }
        window.setTimeout(poll, 15_000);
    }

    window.setTimeout(poll, 15_000);
}
