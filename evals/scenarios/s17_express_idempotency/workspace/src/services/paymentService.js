function badRequest(message) {
  const err = new Error(message);
  err.status = 422;
  return err;
}

function createPaymentService({ paymentRepository, gateway }) {
  return {
    async createPayment({ userId, orderId, amount, idempotencyKey }) {
      if (!orderId) throw badRequest('orderId wajib diisi');
      if (!Number.isInteger(amount) || amount <= 0) throw badRequest('amount harus bilangan bulat positif');

      const charge = await gateway.charge({ amount, reference: orderId });
      return paymentRepository.insert({
        userId,
        orderId,
        amount,
        idempotencyKey: idempotencyKey || null,
        chargeId: charge.id,
        status: 'paid',
      });
    },

    async getPayment(id, userId) {
      const payment = await paymentRepository.findById(id);
      return payment && payment.userId === userId ? payment : null;
    },
  };
}

module.exports = { createPaymentService };
