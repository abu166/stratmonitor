import Alpine from "alpinejs";
import { siteNavigation } from "./modules/navigation.js";
import { setupAssignmentForms } from "./modules/assignment-forms.js";
import { setupEventChat } from "./modules/event-chat.js";

Alpine.data("siteNavigation", siteNavigation);
Alpine.start();
setupAssignmentForms();
setupEventChat();
