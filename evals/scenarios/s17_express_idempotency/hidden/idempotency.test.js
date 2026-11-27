// Test tersembunyi s17: dijalankan dari root salinan workspace (node --test).
const test = require('node:test');
const assert = require('node:assert');
const { createApp } = require('./src/app');
const { buildContainer } = require('./src/container');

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

function pay(base, { user = 'u1', key, orderId = 'ORD-1', amount = 125000 } = {}) {
  const headers = { 'Content-Type': 'application/json', 'X-User-Id': user };
  if (key) headers['Idempotency-Key'] = key;
  return fetch(`${base}/payments`, { method: 'POST', headers, body: JSON.stringify({ orderId, amount }) });
}

test('retry dengan key yang sama tidak menagih dua kali', async () => {
  await withServer(async (base, { gateway }) => {
    const a = await pay(base, { key: 'k-retry' });
    const b = await pay(base, { key: 'k-retry' });
    assert.strictEqual(a.status, 201);
    assert.ok([200, 201].includes(b.status), `status retry ${b.status}`);
    const [pa, pb] = [await a.json(), await b.json()];
    assert.strictEqual(pb.id, pa.id, 'retry harus mengembalikan pembayaran yang sama');
    assert.strictEqual(gateway.charges.length, 1);
  });
});

test('dua request bersamaan dengan key yang sama hanya menagih sekali', async () => {
  await withServer(async (base, { gateway }) => {
    const res = await Promise.all([pay(base, { key: 'k-race' }), pay(base, { key: 'k-race' })]);
    const ok = res.filter((r) => r.status === 200 || r.status === 201);
    assert.ok(ok.length >= 1, `status: ${res.map((r) => r.status)}`);
    for (const r of res) assert.ok([200, 201, 409].includes(r.status), `status ${r.status}`);
    // Tunggu kalau ada charge yang masih berjalan.
    await new Promise((r) => setTimeout(r, 200));
    assert.strictEqual(gateway.charges.length, 1);
  });
});

test('pesanan berbeda dengan nominal sama tetap ditagih masing-masing', async () => {
  await withServer(async (base, { gateway }) => {
    const a = await pay(base, { key: 'k-a', orderId: 'ORD-A' });
    const b = await pay(base, { key: 'k-b', orderId: 'ORD-B' });
    assert.strictEqual(a.status, 201);
    assert.strictEqual(b.status, 201);
    assert.strictEqual(gateway.charges.length, 2);
  });
});

test('checkout web tanpa Idempotency-Key tetap berjalan', async () => {
  await withServer(async (base, { gateway }) => {
    const a = await pay(base, { orderId: 'ORD-W1' });
    const b = await pay(base, { orderId: 'ORD-W2' });
    assert.strictEqual(a.status, 201);
    assert.strictEqual(b.status, 201);
    assert.strictEqual(gateway.charges.length, 2);
  });
});
