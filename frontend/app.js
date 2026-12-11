import Alpine from "alpinejs";
import { siteNavigation } from "./modules/navigation.js";
import { setupAssignmentForms } from "./modules/assignment-forms.js";
import { setupEventChat } from "./modules/event-chat.js";

import { setupFormJourneys } from "./modules/form-journeys.js";
import { setupImportStatus } from "./modules/import-status.js";

Alpine.data("siteNavigation", siteNavigation);
Alpine.start();
setupAssignmentForms();
setupEventChat();
setupFormJourneys();
setupImportStatus();
