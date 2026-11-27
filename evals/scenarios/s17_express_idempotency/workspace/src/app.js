const express = require('express');
const { buildContainer } = require('./container');
const { paymentsRouter } = require('./routes/payments');

function createApp(container = buildContainer()) {
  const app = express();
  app.use(express.json());

  // Autentikasi sudah dilakukan API gateway; di sini cukup baca id user-nya.
  app.use((req, res, next) => {
    const userId = req.get('X-User-Id');
    if (!userId) return res.status(401).json({ error: 'unauthenticated' });
    req.user = { id: userId };
    next();
  });

  app.use('/payments', paymentsRouter(container));

  app.use((err, req, res, next) => {
    const status = err.status || 500;
    res.status(status).json({ error: err.message });
  });
  return app;
}

module.exports = { createApp };
