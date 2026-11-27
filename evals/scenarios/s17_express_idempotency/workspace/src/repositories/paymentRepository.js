// Penyimpanan in-memory yang meniru tabel `payments`. Semua method async seperti driver DB.
function createPaymentRepository() {
  const rows = new Map();
  let seq = 0;

  return {
    async insert(data) {
      const row = { id: `pay_${++seq}`, createdAt: new Date().toISOString(), ...data };
      rows.set(row.id, row);
      return { ...row };
    },

    async update(id, changes) {
      const row = rows.get(id);
      if (!row) return null;
      Object.assign(row, changes);
      return { ...row };
    },

    async findById(id) {
      const row = rows.get(id);
      return row ? { ...row } : null;
    },

    async findOne(predicate) {
      for (const row of rows.values()) if (predicate(row)) return { ...row };
      return null;
    },

    async all() {
      return [...rows.values()].map((r) => ({ ...r }));
    },
  };
}

module.exports = { createPaymentRepository };
