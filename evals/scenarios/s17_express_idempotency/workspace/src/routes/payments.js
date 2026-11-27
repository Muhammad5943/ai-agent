const express = require('express');

function paymentsRouter({ paymentsController }) {
  const router = express.Router();
  router.post('/', paymentsController.create);
  router.get('/:id', paymentsController.show);
  return router;
}

module.exports = { paymentsRouter };
