export function siteNavigation() {
    return {
        opened: false,
        wideScreen: false,
        mediaQuery: null,
        handleResize: null,

        init() {
            this.mediaQuery = window.matchMedia("(min-width: 48rem)");
            this.wideScreen = this.mediaQuery.matches;
            this.handleResize = ({ matches }) => {
                this.wideScreen = matches;
                if (matches) this.opened = false;
            };
            this.mediaQuery.addEventListener("change", this.handleResize);
        },

        destroy() {
            this.mediaQuery.removeEventListener("change", this.handleResize);
        },

        get sidebarInactive() {
            return !this.wideScreen && !this.opened;
        },

        get sidebarModal() {
            return this.opened && !this.wideScreen;
        },

        get sidebarRole() {
            return this.sidebarModal ? "dialog" : null;
        },

        get sidebarClasses() {
            return { "sidebar-open": this.opened };
        },

        open() {
            this.opened = true;
            this.$nextTick(() => this.$refs.sidebar.querySelector("a").focus());
        },

        close() {
            if (!this.opened) return;
            this.opened = false;
            this.$nextTick(() => this.$refs.trigger.focus());
        },

        dismiss(event) {
            if (this.sidebarModal) {
                event.preventDefault();
                this.close();
                return;
            }
            const disclosure = this.$el.querySelector("[data-disclosure][open]");
            if (disclosure) {
                event.preventDefault();
                disclosure.open = false;
                disclosure.querySelector("summary").focus();
            }
        },

        trapFocus(event) {
            if (!this.sidebarModal) return;
            const sidebar = this.$refs.sidebar;
            const items = Array.from(sidebar.querySelectorAll("a[href], button:not([disabled])"))
                .filter(item => item.getClientRects().length);
            const active = document.activeElement;
            const boundary = event.shiftKey ? items[0] : items.at(-1);
            if (active === boundary || !sidebar.contains(active)) {
                event.preventDefault();
                (event.shiftKey ? items.at(-1) : items[0])?.focus();
            }
        },
    };
}
