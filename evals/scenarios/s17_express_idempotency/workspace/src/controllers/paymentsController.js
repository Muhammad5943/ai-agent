function createPaymentsController({ paymentService }) {
  return {
    async create(req, res, next) {
      try {
        const payment = await paymentService.createPayment({
          userId: req.user.id,
          orderId: req.body.orderId,
          amount: req.body.amount,
          idempotencyKey: req.get('Idempotency-Key'),
        });
        res.status(201).json(payment);
      } catch (err) {
        next(err);
      }
    },

    async show(req, res, next) {
      try {
        const payment = await paymentService.getPayment(req.params.id, req.user.id);
        if (!payment) return res.status(404).json({ error: 'not found' });
        res.json(payment);
      } catch (err) {
        next(err);
      }
    },
  };
}

module.exports = { createPaymentsController };
