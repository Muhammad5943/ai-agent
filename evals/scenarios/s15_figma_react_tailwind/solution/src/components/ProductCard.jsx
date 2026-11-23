export default function ProductCard({
  title = 'Kue Lapis Legit',
  price = 'Rp 85.000',
  description = 'Lapisan mentega premium, dipanggang 7 jam.',
  onAdd,
}) {
  return (
    <article className="flex w-80 flex-col gap-4 rounded-xl bg-white p-6 shadow-card">
      <div className="h-[180px] w-full rounded-lg bg-placeholder" aria-hidden="true" />
      <h2 className="text-xl font-bold leading-[1.4] text-ink">{title}</h2>
      <p className="text-lg font-semibold leading-[1.4] text-primary">{price}</p>
      <p className="text-sm leading-normal text-muted">{description}</p>
      <button
        type="button"
        onClick={onAdd}
        className="w-full rounded-lg bg-primary px-5 py-3 text-base font-semibold text-white"
      >
        Tambah ke Keranjang
      </button>
    </article>
  )
}
