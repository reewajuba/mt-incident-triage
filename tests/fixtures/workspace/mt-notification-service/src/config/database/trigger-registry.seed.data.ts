export const TRIGGER_REGISTRY_SEED_ROWS: TriggerRegistrySeedRow[] = [
  {
    triggerCode: "P-1",
    eventCode: "project_published",
    eventName: "Project Published",
    routingKey: "project.published",
    templateKey:
      "notifProjectPublishedOwner / notifProjectPublishedViewer",
    recipientType: "PERM",
  },
  {
    triggerCode: "U-1",
    eventCode: "user_profile_updated",
    eventName: "Profile Updated",
    routingKey: "user.profile.updated",
    templateKey: "notifUserProfileUpdated",
    recipientType: "ACTOR",
  },
  {
    triggerCode: "R-9",
    eventCode: "reporting_window_missed",
    eventName: "Reporting Missed",
    routingKey: "reporting.window.missed",
    templateKey: "notifReportingMissed",
    recipientType: "SCHEDULED",
  },
  {
    triggerCode: "Z-1",
    eventCode: "orphan",
    eventName: "Nothing emits this",
    routingKey: "orphan.routing.key",
    templateKey: "notifOrphan",
    recipientType: "PERM",
  },
];
