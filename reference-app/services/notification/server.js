"use strict";
const { createService } = require("../common_js/runtime");

const sent = [];

async function sendNotification(body, faults) {
  if (!body.order_id || !body.user_id) {
    return [400, { detail: "order_id and user_id are required" }];
  }
  const message = `Order ${body.order_id} confirmed for ${body.amount}`;
  const status = faults.notification_queue_lag ? "QUEUED" : "SENT";
  sent.push({ order_id: body.order_id, message, status });
  return [200, { status, message }];
}

async function listNotifications() {
  return [200, { notifications: sent.slice(-50) }];
}

createService("notification-service", {
  "POST /api/notifications": sendNotification,
  "GET /api/notifications": listNotifications,
});
