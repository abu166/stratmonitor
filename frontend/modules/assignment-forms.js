export function setupAssignmentForms() {
    for (const formset of document.querySelectorAll("[data-assignment-formset]")) {
        const button = formset.querySelector("[data-add-assignment]");
        const rows = formset.querySelector("[data-assignment-rows]");
        const template = formset.querySelector("[data-assignment-template]");
        const total = formset.querySelector("[name='assignments-TOTAL_FORMS']");
        const maximum = formset.querySelector("[name='assignments-MAX_NUM_FORMS']");
        button.disabled = Number(total.value) >= Number(maximum.value);
        button.addEventListener("click", () => {
            const index = Number(total.value);
            if (index >= Number(maximum.value)) return;
            const row = template.content.cloneNode(true);
            for (const element of row.querySelectorAll("[id], [name], [for], [aria-describedby]")) {
                for (const attribute of ["id", "name", "for", "aria-describedby"]) {
                    const value = element.getAttribute(attribute);
                    if (value) element.setAttribute(attribute, value.replaceAll("__prefix__", index));
                }
            }
            const firstSelect = row.querySelector("select");
            rows.append(row);
            total.value = index + 1;
            button.disabled = Number(total.value) >= Number(maximum.value);
            firstSelect.focus();
        });
    }
}
