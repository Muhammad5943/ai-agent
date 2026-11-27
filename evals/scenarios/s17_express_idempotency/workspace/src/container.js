const { createPaymentRepository } = require('./repositories/paymentRepository');
const { createGateway } = require('./gateway/gateway');
const { createPaymentService } = require('./services/paymentService');
const { createPaymentsController } = require('./controllers/paymentsController');

function buildContainer(overrides = {}) {
  const paymentRepository = overrides.paymentRepository || createPaymentRepository();
  const gateway = overrides.gateway || createGateway();
  const paymentService = createPaymentService({ paymentRepository, gateway });
  const paymentsController = createPaymentsController({ paymentService });
  return { paymentRepository, gateway, paymentService, paymentsController };
}

module.exports = { buildContainer };
