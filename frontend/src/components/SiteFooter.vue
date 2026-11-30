<script setup lang="ts">
import { computed } from "vue";
import type { PublicSiteConfig } from "../types";

const props = withDefaults(
  defineProps<{ config: PublicSiteConfig | null; showBrand?: boolean }>(),
  { showBrand: true },
);
const registrations = computed(() =>
  (["icp", "psb"] as const).flatMap((kind) => {
    const item = props.config?.[kind];
    return item?.visible === true &&
      typeof item.text === "string" &&
      item.text.trim()
      ? [{ kind, text: item.text, url: safeLink(item.url) }]
      : [];
  }),
);
function safeLink(value: string): string {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password
      ? url.href
      : "";
  } catch {
    return "";
  }
}
</script>

<template>
  <footer class="site-footer" role="contentinfo" aria-label="网站页脚">
    <div v-if="showBrand" class="page-footer">
      <span>LinkFlow</span><span>每一次连接，都有新的可能。</span>
    </div>
    <div
      v-if="registrations.length"
      class="footer-registration"
      aria-label="网站备案信息"
    >
      <template v-for="item in registrations" :key="item.kind">
        <a
          v-if="item.url"
          :class="`${item.kind}-link`"
          :href="item.url"
          target="_blank"
          rel="noopener noreferrer"
        >
          <img
            v-if="item.kind === 'psb'"
            src="/psb-badge.png"
            alt=""
            aria-hidden="true"
            width="16"
            height="16"
          />
          <span>{{ item.text }}</span>
        </a>
        <span v-else :class="`${item.kind}-text`">{{ item.text }}</span>
      </template>
    </div>
  </footer>
</template>

<style scoped>
.site-footer {
  width: 100%;
  min-width: 0;
}
.footer-registration {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 10px 22px;
  padding: 12px 0 24px;
  color: #718391;
  font-size: 12px;
  line-height: 1.8;
}
.footer-registration a,
.footer-registration > span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  max-width: 100%;
  overflow-wrap: anywhere;
}
.footer-registration a:hover {
  color: #087f75;
  text-decoration: underline;
}
.footer-registration img {
  flex-shrink: 0;
  object-fit: contain;
}
.footer-registration a > span {
  min-width: 0;
  overflow-wrap: anywhere;
}
@media (max-width: 540px) {
  .footer-registration {
    gap: 8px 16px;
    font-size: 11px;
  }
}
</style>
