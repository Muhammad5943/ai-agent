const db = require('../db');

const STATUSES = ['pending', 'paid', 'shipped', 'cancelled'];

async function listOrders(userId, { status, page, limit }) {
  const offset = page * limit;
  let sql = 'SELECT * FROM orders WHERE user_id = ?';
  if (status) {
    sql += ` AND status = '${status}'`;
  }
  sql += ' ORDER BY created_at DESC LIMIT ? OFFSET ?';
  return db.all(sql, [userId, limit, offset]);
}

async function createOrder(userId, { items }) {
  if (!Array.isArray(items) || items.length === 0) {
    const err = new Error('items wajib diisi');
    err.status = 422;
    throw err;
  }
  for (const item of items) {
    if (!item.sku || !Number.isInteger(item.qty) || item.qty <= 0) {
      const err = new Error(`item tidak valid: ${JSON.stringify(item)}`);
      err.status = 422;
      throw err;
    }
  }
  const result = await db.run(
    'INSERT INTO orders (user_id, status, items, created_at) VALUES (?, ?, ?, ?)',
    [userId, 'pending', JSON.stringify(items), new Date().toISOString()],
  );
  return { id: result.lastID, userId, status: 'pending', items };
}

module.exports = { listOrders, createOrder, STATUSES };
