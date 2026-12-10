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

        get sidebarClasses() {
            return { "sidebar-open": this.opened };
        },

        open() {
            this.opened = true;
            this.$nextTick(() => this.$el.querySelector("#sidebar a").focus());
        },

        close() {
            if (!this.opened) return;
            this.opened = false;
            this.$refs.trigger.focus();
        },
    };
}
