<script setup>
defineProps({
  title: { type: String, default: 'Kue Lapis Legit' },
  price: { type: String, default: 'Rp 85.000' },
  description: { type: String, default: 'Lapisan mentega premium, dipanggang 7 jam.' },
})
defineEmits(['add'])
</script>

<template>
  <article class="card product-card border-0">
    <div class="card-body d-flex flex-column">
      <div class="product-card__image w-100" aria-hidden="true"></div>
      <h2 class="h5 fw-bold mb-0">{{ title }}</h2>
      <p class="fs-5 fw-semibold text-primary mb-0">{{ price }}</p>
      <p class="small text-secondary mb-0">{{ description }}</p>
      <button type="button" class="btn btn-primary w-100 fw-semibold" @click="$emit('add')">
        Tambah ke Keranjang
      </button>
    </div>
  </article>
</template>
