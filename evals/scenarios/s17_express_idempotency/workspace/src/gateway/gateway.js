// Pembungkus gateway pembayaran. Versi lokal: mencatat charge dan butuh waktu seperti
// panggilan jaringan sungguhan (± 50 ms).
function createGateway({ latencyMs = 50 } = {}) {
  const charges = [];
  return {
    charges,
    async charge({ amount, reference }) {
      await new Promise((r) => setTimeout(r, latencyMs));
      const charge = { id: `ch_${charges.length + 1}`, amount, reference };
      charges.push(charge);
      return charge;
    },
  };
}

module.exports = { createGateway };
