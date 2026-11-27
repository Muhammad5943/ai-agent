const express = require('express');
const orderService = require('../services/orderService');

const router = express.Router();

router.get('/', async (req, res, next) => {
  try {
    const page = Math.max(Number(req.query.page) || 1, 1);
    // FIXME: kalau ?limit=abc apa jadi NaN dan query-nya rusak?
    const limit = Math.min(Number(req.query.limit) || 20, 100);
    const orders = await orderService.listOrders(req.user.id, {
      status: req.query.status,
      page,
      limit,
    });
    res.json({ page, limit, data: orders });
  } catch (err) {
    next(err);
  }
});

router.post('/', (req, res) => {
  const order = orderService.createOrder(req.user.id, req.body);
  res.status(201).json(order);
});

module.exports = router;
