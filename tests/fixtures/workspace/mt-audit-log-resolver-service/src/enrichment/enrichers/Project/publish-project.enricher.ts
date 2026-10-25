export const publishProjectEnricher: Enricher = {
  key: "publishProject",
  resolveRoutingKey: (operationState) =>
    operationState === "success" ? "project.published" : "project.publish.failed",
  enrich: async (envelope) => envelope,
};

export const updateProfileEnricher: Enricher = {
  key: "updateProfile",
  resolveRoutingKey: () => "user.profile.updated",
  enrich: async (envelope) => envelope,
};

export const schedulerOnlyEnricher: Enricher = {
  key: "quarterlyReportingMissed",
  resolveRoutingKey: () => "reporting.window.missed",
  enrich: async (envelope) => envelope,
};
