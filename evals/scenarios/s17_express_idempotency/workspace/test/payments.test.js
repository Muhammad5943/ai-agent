const test = require('node:test');
const assert = require('node:assert');
const { createApp } = require('../src/app');
const { buildContainer } = require('../src/container');

async function withServer(fn) {
  const container = buildContainer();
  const server = createApp(container).listen(0);
  await new Promise((r) => server.once('listening', r));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    await fn(base, container);
  } finally {
    server.close();
  }
}

test('membuat pembayaran', async () => {
  await withServer(async (base, { gateway }) => {
    const res = await fetch(`${base}/payments`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-User-Id': 'u1' },
      body: JSON.stringify({ orderId: 'ORD-1', amount: 125000 }),
    });
    assert.strictEqual(res.status, 201);
    const body = await res.json();
    assert.strictEqual(body.amount, 125000);
    assert.strictEqual(gateway.charges.length, 1);
  });
});

test('amount tidak valid ditolak', async () => {
  await withServer(async (base) => {
    const res = await fetch(`${base}/payments`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-User-Id': 'u1' },
      body: JSON.stringify({ orderId: 'ORD-1', amount: -5 }),
    });
    assert.strictEqual(res.status, 422);
  });
});
