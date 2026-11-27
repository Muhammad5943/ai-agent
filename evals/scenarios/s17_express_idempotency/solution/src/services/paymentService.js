function badRequest(message) {
  const err = new Error(message);
  err.status = 422;
  return err;
}

function createPaymentService({ paymentRepository, gateway }) {
  // Request yang sedang diproses per (user, key). Dicek dan diisi tanpa await di antaranya,
  // jadi retry yang datang bersamaan menunggu hasil yang sama, bukan menagih lagi.
  const inFlight = new Map();

  async function charge({ userId, orderId, amount, idempotencyKey }) {
    const c = await gateway.charge({ amount, reference: orderId });
    return paymentRepository.insert({
      userId, orderId, amount, idempotencyKey: idempotencyKey || null, chargeId: c.id, status: 'paid',
    });
  }

  return {
    async createPayment(input) {
      const { userId, orderId, amount, idempotencyKey } = input;
      if (!orderId) throw badRequest('orderId wajib diisi');
      if (!Number.isInteger(amount) || amount <= 0) throw badRequest('amount harus bilangan bulat positif');
      if (!idempotencyKey) return charge(input);

      const scope = `${userId}:${idempotencyKey}`;
      if (inFlight.has(scope)) return inFlight.get(scope);
      const pending = (async () => {
        const existing = await paymentRepository.findOne(
          (p) => p.userId === userId && p.idempotencyKey === idempotencyKey);
        return existing || charge(input);
      })();
      inFlight.set(scope, pending);
      try {
        return await pending;
      } finally {
        inFlight.delete(scope);
      }
    },

    async getPayment(id, userId) {
      const payment = await paymentRepository.findById(id);
      return payment && payment.userId === userId ? payment : null;
    },
  };
}

module.exports = { createPaymentService };
