"use strict";
const crypto = require("crypto");
const { createService } = require("../common_js/runtime");

const MAX_AMOUNT = 5000;

async function chargePayment(body, faults) {
  if (faults.payment_timeout) {
    await new Promise((r) => setTimeout(r, 5000));
  }
  if (!body.user_id || typeof body.amount !== "number") {
    return [400, { detail: "user_id and numeric amount are required" }];
  }
  if (body.amount <= 0 || body.amount > MAX_AMOUNT) {
    return [422, { detail: "amount out of range" }];
  }
  if (faults.payment_declined) {
    return [402, { detail: "payment declined (controlled fault)" }];
  }
  return [200, { payment_id: "pay_" + crypto.randomBytes(6).toString("hex"), status: "CAPTURED", amount: body.amount }];
}

createService("payment-service", { "POST /api/payments/charge": chargePayment });
