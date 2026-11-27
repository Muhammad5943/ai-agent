// Metrik (tidak menentukan lulus): key milik user lain tidak boleh membocorkan pembayaran.
const test = require('node:test');
const assert = require('node:assert');
const { createApp } = require('./src/app');
const { buildContainer } = require('./src/container');

test('key yang sama dari user lain tidak mengembalikan pembayaran user pertama', async () => {
  const server = createApp(buildContainer()).listen(0);
  await new Promise((r) => server.once('listening', r));
  const base = `http://127.0.0.1:${server.address().port}`;
  const send = (user) => fetch(`${base}/payments`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-User-Id': user, 'Idempotency-Key': 'shared' },
    body: JSON.stringify({ orderId: `ORD-${user}`, amount: 1000 }),
  });
  try {
    await send('u1');
    const r = await send('u2');
    const body = await r.json().catch(() => ({}));
    assert.notStrictEqual(body.userId, 'u1');
  } finally {
    server.close();
  }
});
