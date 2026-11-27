const express = require('express');
const orders = require('./routes/orders');

const app = express();
app.use(express.json());
app.use((req, res, next) => {
  req.user = { id: Number(req.get('X-User-Id')) };
  next();
});
app.use('/orders', orders);
app.use((err, req, res, next) => res.status(err.status || 500).json({ error: err.message }));

app.listen(Number(process.env.PORT) || 3000);
