export const config = {
  rabbitmq: {
    rawRoutingPrefix: process.env.RAW_ROUTING_PREFIX ?? "audit.raw",
  },
};
