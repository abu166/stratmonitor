export function setupImportStatus() {
    const confirm = document.querySelector("[data-import-confirm]");
    if (confirm) {
        const choice = confirm.elements.apply_statuses;
        const update = () => {
            confirm.querySelector('[data-apply-summary="yes"]').hidden = !choice.checked;
            confirm.querySelector('[data-apply-summary="no"]').hidden = choice.checked;
        };
        choice.addEventListener("change", update);
        update();
    }

    const live = document.querySelector("[data-import-wait]");
    if (!live) return;
    const destination = document.querySelector("[data-import-destination]");

    async function poll() {
        try {
            const response = await fetch(live.dataset.importWait, { headers: { Accept: "application/json" } });
            if (response.redirected || [403, 404].includes(response.status)) return;
            if (response.ok) {
                const state = await response.json();
                if (live.textContent !== state.status) live.textContent = state.status;
                if (state.destination) {
                    destination.href = state.destination;
                    destination.hidden = false;
                    return;
                }
            }
        } catch {
            // A temporary connection failure leaves manual refresh available.
        }
        window.setTimeout(poll, 3000);
    }

    window.setTimeout(poll, 3000);
}
