// Pembungkus sqlite3 berbasis Promise.
const sqlite3 = require('sqlite3');

const conn = new sqlite3.Database(process.env.DB_PATH || 'orders.db');

function all(sql, params = []) {
  return new Promise((resolve, reject) =>
    conn.all(sql, params, (err, rows) => (err ? reject(err) : resolve(rows))));
}

function run(sql, params = []) {
  return new Promise((resolve, reject) =>
    conn.run(sql, params, function onRun(err) { return err ? reject(err) : resolve(this); }));
}

module.exports = { all, run };
