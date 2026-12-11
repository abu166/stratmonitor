export function setupFormJourneys() {
    const summary = document.querySelector("[data-error-summary]");
    summary?.focus();
    summary?.addEventListener("click", event => {
        const link = event.target.closest("a[href^='#']");
        if (link) document.getElementById(link.hash.slice(1))?.focus();
    });
    if (!summary && window.location.hash === "#notification-bell") {
        document.getElementById("notification-bell")?.focus();
    }

    const filters = document.querySelector("[data-responsive-filters]");
    if (filters) {
        const desktop = window.matchMedia("(min-width: 48rem)");
        const resize = () => { filters.open = desktop.matches || Boolean(filters.querySelector(".errorlist")); };
        resize();
        desktop.addEventListener("change", resize);
    }

    const budget = document.getElementById("report-upload-budget");
    if (budget) {
        const limits = JSON.parse(budget.textContent);
        const input = document.querySelector("[data-report-upload] input[type=file]");
        input?.addEventListener("change", () => {
            const bytes = Array.from(input.files).reduce((total, file) => total + file.size, 0);
            input.setCustomValidity(
                bytes > limits.bytes || (limits.files !== null && input.files.length > limits.files)
                    ? input.dataset.budgetError : "",
            );
            if (input.validationMessage) input.reportValidity();
        });
    }
}
