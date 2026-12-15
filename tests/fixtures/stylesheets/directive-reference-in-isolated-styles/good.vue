<template>
  <article class="card">
    <h2 class="card-title"><slot /></h2>
  </article>
</template>

<style scoped>
@reference "../assets/main.css";

.card {
  @apply rounded-lg border p-4 shadow-sm;
}

.card-title {
  @apply text-lg font-semibold text-brand-700 hover:underline;
}
</style>
