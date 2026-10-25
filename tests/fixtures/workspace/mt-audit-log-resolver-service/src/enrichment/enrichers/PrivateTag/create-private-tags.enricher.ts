import { Enricher } from "../../types";

const matches = (e: InboundEnvelope) =>
  e.source.operation === "createPrivateTags" &&
  e.source.operationState === "success";

export const createPrivateTagsEnricher: Enricher = {
  key: "createPrivateTags",
  resolveRoutingKey: (_operationState, _envelope) => 'user.tag.created',
  enrich: async (envelope) => envelope,
};
