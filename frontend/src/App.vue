<script setup lang="ts">
import {
  computed,
  nextTick,
  onMounted,
  onUnmounted,
  reactive,
  ref,
  watch,
} from "vue";
import {
  ArrowDownToLine,
  ArrowRight,
  ArrowUpRight,
  BarChart3,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  ExternalLink,
  Link2,
  LoaderCircle,
  LogOut,
  Menu,
  MoreHorizontal,
  Pencil,
  Plus,
  QrCode,
  RefreshCw,
  Search,
  Settings,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-vue-next";
import { api, ApiError, send } from "./api";
import SiteFooter from "./components/SiteFooter.vue";
import type { PublicSiteConfig } from "./types";
import type { Link, QR, Stats, Distribution } from "./types";

type Tab = "overview" | "links" | "qrcodes" | "statistics" | "settings";
const siteConfig = ref<PublicSiteConfig | null>(null);
type Modal = "link" | "qr" | "preview" | "rebind" | "detail" | null;
const nav = [
  { id: "overview", label: "概览", icon: BarChart3 },
  { id: "links", label: "活链接", icon: Link2 },
  { id: "qrcodes", label: "二维码", icon: QrCode },
  { id: "statistics", label: "访问统计", icon: RefreshCw },
  { id: "settings", label: "账号设置", icon: Settings },
] as const;
const active = ref<Tab>("overview"),
  authenticated = ref(false),
  checking = ref(true),
  username = ref(""),
  baseURL = ref("");
const loginForm = reactive({ username: "admin", password: "" });
const busy = ref(false),
  loading = ref(false),
  menuOpen = ref(false);
const toast = ref(""),
  toastError = ref(false);
let toastTimer: ReturnType<typeof setTimeout>;
function notify(message: string, error = false) {
  toast.value = message;
  toastError.value = error;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (toast.value = ""), 5500);
}
function fail(error: unknown) {
  notify(error instanceof Error ? error.message : "操作失败，请重试", true);
}
async function perform(job: () => Promise<void>) {
  busy.value = true;
  try {
    await job();
  } catch (e) {
    fail(e);
  } finally {
    busy.value = false;
  }
}
function expired() {
  const wasAuthenticated = authenticated.value;
  authenticated.value = false;
  modal.value = null;
  if (wasAuthenticated) notify("登录已过期，请重新登录", true);
}
async function login() {
  await perform(async () => {
    await api("/auth/login", send("POST", loginForm));
    loginForm.password = "";
    await checkSession();
    notify("欢迎回来");
  });
}
async function checkSession() {
  const me = await api("/auth/me");
  username.value = me.username;
  baseURL.value = me.public_base_url;
  authenticated.value = true;
  await refresh();
}
function navigate(tab: Tab) {
  active.value = tab;
  menuOpen.value = false;
  location.hash = tab;
}
function hashChanged() {
  const tab = location.hash.slice(1);
  if (nav.some((item) => item.id === tab)) active.value = tab as Tab;
}
onMounted(async () => {
  api<PublicSiteConfig>("/site-config")
    .then((value) => {
      siteConfig.value = value;
    })
    .catch(() => {});
  hashChanged();
  window.addEventListener("hashchange", hashChanged);
  window.addEventListener("session-expired", expired);
  try {
    await checkSession();
  } catch (e) {
    if (!(e instanceof ApiError && e.status === 401)) fail(e);
  } finally {
    checking.value = false;
  }
});
onUnmounted(() => {
  window.removeEventListener("hashchange", hashChanged);
  window.removeEventListener("session-expired", expired);
  clearTimeout(toastTimer);
  clearTimeout(searchTimer);
});
watch(active, () => {
  if (authenticated.value) refresh();
});
async function logout() {
  await perform(async () => {
    await api("/auth/logout", send("POST"));
    authenticated.value = false;
  });
}

const links = ref<Link[]>([]),
  qrs = ref<QR[]>([]),
  linkTotal = ref(0),
  qrTotal = ref(0);
const search = ref(""),
  linkStatus = ref(""),
  qrKind = ref(""),
  page = ref(1),
  selected = ref<number[]>([]);
const currentTotal = computed(() =>
  active.value === "qrcodes" ? qrTotal.value : linkTotal.value,
);
const currentItems = computed(() =>
  active.value === "qrcodes" ? qrs.value : links.value,
);
const allSelected = computed(
  () =>
    currentItems.value.length > 0 &&
    currentItems.value.every((item) => selected.value.includes(item.id)),
);
function selectAll() {
  if (allSelected.value)
    selected.value = selected.value.filter(
      (id) => !currentItems.value.some((item) => item.id === id),
    );
  else
    selected.value = [
      ...new Set([
        ...selected.value,
        ...currentItems.value.map((item) => item.id),
      ]),
    ];
}
let listSequence = 0;
async function loadList() {
  const seq = ++listSequence;
  const query = new URLSearchParams({
    search: search.value,
    page: String(page.value),
    page_size: "20",
  });
  if (active.value === "qrcodes") {
    if (qrKind.value) query.set("kind", qrKind.value);
    const data = await api<{ items: QR[]; total: number }>("/qrcodes?" + query);
    if (seq === listSequence) {
      qrs.value = data.items;
      qrTotal.value = data.total;
    }
  } else {
    if (linkStatus.value && active.value === "links")
      query.set("status", linkStatus.value);
    const data = await api<{ items: Link[]; total: number }>("/links?" + query);
    if (seq === listSequence) {
      links.value = data.items;
      linkTotal.value = data.total;
    }
  }
}
let searchTimer: ReturnType<typeof setTimeout>;
watch([search, linkStatus, qrKind], () => {
  page.value = 1;
  selected.value = [];
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => loadList().catch(fail), 250);
});
watch(page, () => loadList().catch(fail));
watch(active, () => {
  search.value = "";
  linkStatus.value = "";
  qrKind.value = "";
  page.value = 1;
  selected.value = [];
});

const localDate = (date: Date) =>
  new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(date);
const endDate = ref(localDate(new Date())),
  startDate = ref(localDate(new Date(Date.now() - 29 * 86400000)));
const stats = ref<Stats | null>(null),
  statsPage = ref(1),
  statsLink = ref<number | null>(null),
  statsQR = ref<number | null>(null),
  statsLabel = ref("全部访问");
let statSequence = 0;
async function loadStats() {
  const seq = ++statSequence;
  const query = new URLSearchParams({
    start: startDate.value,
    end: endDate.value,
    page: String(statsPage.value),
  });
  if (statsLink.value) query.set("link_id", String(statsLink.value));
  if (statsQR.value) query.set("qr_id", String(statsQR.value));
  const data = await api<Stats>("/statistics?" + query);
  if (seq === statSequence) stats.value = data;
}
async function refresh() {
  loading.value = true;
  try {
    if (active.value === "overview")
      await Promise.all([loadList(), loadStats()]);
    if (active.value === "links" || active.value === "qrcodes")
      await loadList();
    if (active.value === "statistics") await loadStats();
  } catch (e) {
    fail(e);
  } finally {
    loading.value = false;
  }
}
function showStats(kind?: "link" | "qr", entity?: Link | QR) {
  statsLink.value = kind === "link" ? entity!.id : null;
  statsQR.value = kind === "qr" ? entity!.id : null;
  statsLabel.value = entity?.title || "全部访问";
  statsPage.value = 1;
  modal.value = null;
  if (active.value === "statistics") loadStats().catch(fail);
  else navigate("statistics");
}
async function changeStatsPage(delta: number) {
  statsPage.value += delta;
  await loadStats().catch(fail);
}
const trend = computed(() => {
  const map = new Map(
    stats.value?.trend.map((point) => [point.day, point]) || [],
  );
  const days = [];
  const start = new Date(startDate.value + "T00:00:00Z").getTime(),
    end = new Date(endDate.value + "T00:00:00Z").getTime();
  for (let at = start; at <= end && days.length < 367; at += 86400000) {
    const day = new Date(at).toISOString().slice(0, 10);
    days.push(map.get(day) || { day, pv: 0, uv: 0 });
  }
  return days;
});
const maxTrend = computed(() => Math.max(3, ...trend.value.map((p) => p.pv)));
function points(key: "pv" | "uv") {
  return trend.value
    .map(
      (p, i) =>
        `${30 + (i * 840) / Math.max(1, trend.value.length - 1)},${185 - (p[key] / maxTrend.value) * 145}`,
    )
    .join(" ");
}
const formatNumber = (value = 0) =>
  new Intl.NumberFormat("zh-CN").format(value);
const formatTime = (value: string | null) =>
  value
    ? new Intl.DateTimeFormat("zh-CN", {
        timeZone: "Asia/Shanghai",
        dateStyle: "short",
        timeStyle: "short",
        hour12: false,
      }).format(new Date(value))
    : "永久";
const statusText: Record<string, string> = {
  active: "正常",
  disabled: "已停用",
  scheduled: "待生效",
  expired: "已到期",
  exhausted: "次数用完",
  deleted: "已删除",
};
const dateInput = (value: string | null) =>
  value
    ? new Date(new Date(value).getTime() + 8 * 3600000)
        .toISOString()
        .slice(0, 16)
    : "";
const isoInput = (value: string) =>
  value ? new Date(value + ":00+08:00").toISOString() : null;

const modal = ref<Modal>(null),
  dialog = ref<HTMLDialogElement | null>(null),
  editingId = ref<number | null>(null);
const detail = ref<Link | null>(null),
  history = ref<any[]>([]),
  preview = ref<QR | null>(null),
  exportSize = ref(1024),
  previewVersion = ref(0);
const previewURL = computed(() =>
  preview.value
    ? `/api/v1/qrcodes/${preview.value.id}/image?size=${exportSize.value}&v=${previewVersion.value}`
    : "",
);
watch(modal, async (value) => {
  if (value) {
    await nextTick();
    if (dialog.value && !dialog.value.open) dialog.value.showModal();
  } else dialog.value?.close();
});
function closeModal() {
  modal.value = null;
  createFromQR.value = false;
}
const linkForm = reactive({
  title: "",
  code: "",
  target_url: "",
  note: "",
  redirect_type: 302,
  enabled: true,
  starts_at: "",
  expires_at: "",
  max_visits: null as number | null,
});
const createFromQR = ref(false);
function editLink(link?: Link, fromQR = false) {
  editingId.value = link?.id || null;
  createFromQR.value = fromQR;
  Object.assign(linkForm, {
    title: link?.title || "",
    code: link?.code || "",
    target_url: link?.target_url || "",
    note: link?.note || "",
    redirect_type: link?.redirect_type || 302,
    enabled: link?.enabled ?? true,
    starts_at: dateInput(link?.starts_at || null),
    expires_at: dateInput(link?.expires_at || null),
    max_visits: link?.max_visits || null,
  });
  modal.value = "link";
}
async function saveLink() {
  await perform(async () => {
    const { code, ...rest } = linkForm;
    const payload = {
      ...rest,
      starts_at: isoInput(linkForm.starts_at),
      expires_at: isoInput(linkForm.expires_at),
      max_visits: linkForm.max_visits || null,
    };
    const saved = await api<Link>(
      editingId.value ? "/links/" + editingId.value : "/links",
      send(
        editingId.value ? "PUT" : "POST",
        editingId.value ? payload : { ...payload, ...(code ? { code } : {}) },
      ),
    );
    notify(
      editingId.value
        ? "链接已更新，后续访问立即生效"
        : "链接已创建，默认动态二维码已生成",
    );
    if (createFromQR.value && saved.default_qr_id) {
      const qr = await api<QR>("/qrcodes/" + saved.default_qr_id);
      editQR(qr);
    } else modal.value = null;
    await refresh();
  });
}
async function detailLink(link: Link) {
  await perform(async () => {
    [detail.value, history.value] = await Promise.all([
      api<Link>("/links/" + link.id),
      api("/changes?entity_type=link&entity_id=" + link.id),
    ]);
    modal.value = "detail";
  });
}
async function batchAction(
  action: "enable" | "disable" | "delete",
  ids = selected.value,
) {
  if (!ids.length) return;
  if (ids.length > 200)
    return notify("每次最多操作 200 项，请减少选择数量", true);
  const qrMode = active.value === "qrcodes";
  if (
    action === "delete" &&
    !confirm(
      qrMode
        ? `删除 ${ids.length} 个二维码记录？动态入口将失效，静态图片仍可使用。`
        : `删除 ${ids.length} 个链接？短码会永久保留，无法复用。`,
    )
  )
    return;
  await perform(async () => {
    const path = qrMode ? "/qrcodes/batch" : "/links/batch";
    try {
      await api(path, send("POST", { ids, action }));
    } catch (error) {
      if (error instanceof ApiError && error.detail?.requires_confirmation) {
        if (
          !confirm(
            `这些链接关联 ${error.detail.affected_qrcodes} 个动态二维码，删除后它们也会失效。确认删除？`,
          )
        )
          return;
        await api(path, send("POST", { ids, action, confirm_bound: true }));
      } else throw error;
    }
    selected.value = selected.value.filter((id) => !ids.includes(id));
    notify("操作已完成");
    if (action === "delete") page.value = 1;
    await refresh();
  });
}
const qrForm = reactive({
  title: "",
  note: "",
  kind: "dynamic" as "dynamic" | "static",
  content_type: "url",
  content: "",
  link_id: null as number | null,
  foreground: "#102a43",
  background: "#ffffff",
  logo_id: null as string | null,
  enabled: true,
});
const bindingOptions = ref<Link[]>([]),
  bindingSearch = ref(""),
  rebindQR = ref<QR | null>(null),
  bindingId = ref<number | null>(null);
async function searchBindings() {
  try {
    bindingOptions.value = (
      await api(
        "/links?search=" +
          encodeURIComponent(bindingSearch.value) +
          "&page_size=100",
      )
    ).items;
  } catch (e) {
    fail(e);
  }
}
function editQR(qr?: QR) {
  editingId.value = qr?.id || null;
  createFromQR.value = false;
  Object.assign(qrForm, {
    title: qr?.title || "",
    note: qr?.note || "",
    kind: qr?.kind || "dynamic",
    content_type: qr?.content_type || "url",
    content: qr?.content || "",
    link_id: qr?.link_id || null,
    foreground: qr?.foreground || "#102a43",
    background: qr?.background || "#ffffff",
    logo_id: qr?.logo_id || null,
    enabled: qr?.enabled ?? true,
  });
  bindingSearch.value = "";
  searchBindings();
  modal.value = "qr";
}
async function saveQR() {
  await perform(async () => {
    const { kind, content_type, content, link_id, ...style } = qrForm;
    const payload = editingId.value
      ? style
      : {
          ...style,
          kind,
          content_type,
          ...(kind === "dynamic" ? { link_id } : { content }),
        };
    const saved = await api<QR>(
      editingId.value ? "/qrcodes/" + editingId.value : "/qrcodes",
      send(editingId.value ? "PUT" : "POST", payload),
    );
    notify("二维码已保存");
    history.value = [];
    preview.value = saved;
    previewVersion.value++;
    modal.value = "preview";
    await refresh();
  });
}
async function uploadLogo(event: Event) {
  const input = event.target as HTMLInputElement,
    file = input.files?.[0];
  if (!file) return;
  if (file.size > 2 * 1024 * 1024) {
    notify("Logo 不能超过 2 MiB", true);
    return;
  }
  await perform(async () => {
    const form = new FormData();
    form.append("file", file);
    qrForm.logo_id = (
      await api("/uploads/logo", { method: "POST", body: form })
    ).id;
    notify("Logo 已上传，保存后生效");
  });
  input.value = "";
}
async function openPreview(qr: QR) {
  preview.value = qr;
  previewVersion.value++;
  modal.value = "preview";
  try {
    history.value = await api("/changes?entity_type=qr&entity_id=" + qr.id);
  } catch (e) {
    fail(e);
  }
}
function openBinding(qr: QR) {
  rebindQR.value = qr;
  bindingId.value = qr.link_id;
  bindingSearch.value = "";
  searchBindings();
  modal.value = "rebind";
}
async function saveBinding() {
  await perform(async () => {
    const saved = await api<QR>(
      `/qrcodes/${rebindQR.value!.id}/binding`,
      send("POST", { link_id: bindingId.value }),
    );
    notify("已更换绑定，原二维码继续有效");
    preview.value = saved;
    previewVersion.value++;
    modal.value = "preview";
    await refresh();
  });
}
async function copy(value: string | null) {
  if (!value) return;
  try {
    await navigator.clipboard.writeText(value);
    notify("链接已复制");
  } catch {
    prompt("请长按或手动复制链接", value);
  }
}
async function downloadQR(fmt: "png" | "svg") {
  if (!preview.value) return;
  await perform(async () => {
    const response = await fetch(
      `/api/v1/qrcodes/${preview.value!.id}/image?fmt=${fmt}&size=${exportSize.value}&download=true`,
    );
    if (!response.ok)
      throw new Error((await response.json()).detail || "下载失败");
    const url = URL.createObjectURL(await response.blob());
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `linkflow-${preview.value!.code}.${fmt}`;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    notify("已开始下载；微信内可长按预览图片保存");
  });
}
const passwordForm = reactive({
  current_password: "",
  new_password: "",
  confirm_password: "",
});
async function changePassword() {
  if (passwordForm.new_password !== passwordForm.confirm_password)
    return notify("两次输入的新密码不一致", true);
  await perform(async () => {
    await api(
      "/auth/password",
      send("POST", {
        current_password: passwordForm.current_password,
        new_password: passwordForm.new_password,
      }),
    );
    Object.assign(passwordForm, {
      current_password: "",
      new_password: "",
      confirm_password: "",
    });
    authenticated.value = false;
    notify("密码已修改，请重新登录");
  });
}
function distributionMax(items: Distribution[]) {
  return Math.max(1, ...items.map((item) => item.count));
}
</script>

<template>
  <div v-if="checking" class="splash">
    <LoaderCircle class="spin" /> 正在连接 LinkFlow
  </div>
  <div v-else-if="!authenticated" class="login-page">
    <div class="login-story">
      <a class="brand"
        ><span class="brand-icon"><Link2 /></span> LinkFlow</a
      >
      <div>
        <span class="eyebrow">ONE LINK. EVERY POSSIBILITY.</span>
        <h1>链接不变，<br />可能无限。</h1>
        <p>
          让每一次点击，都抵达此刻的答案。<br />活链接与二维码，一处从容管理。
        </p>
        <div class="story-line">
          <span></span><Link2 /><span></span><QrCode /><span></span
          ><ArrowUpRight />
        </div>
      </div>
      <small>LINKFLOW / 链接流转，始终可达</small>
    </div>
    <main class="login-main">
      <form class="login-form" @submit.prevent="login">
        <span class="eyebrow">YOUR WORKSPACE</span>
        <h2>欢迎回来</h2>
        <p class="muted">登录后台，管理你的链接与二维码。</p>
        <label
          >管理员账号<input
            v-model="loginForm.username"
            autocomplete="username"
            required
            maxlength="64"
            placeholder="请输入账号" /></label
        ><label
          >密码<input
            v-model="loginForm.password"
            type="password"
            autocomplete="current-password"
            required
            maxlength="256"
            placeholder="请输入密码" /></label
        ><button class="primary full" :disabled="busy">
          <LoaderCircle v-if="busy" class="spin" :size="18" /><span
            >登录工作台</span
          ><ArrowRight :size="18" />
        </button>
        <div class="secure-note">
          <ShieldCheck :size="16" /> 管理后台需要登录，公开链接无需登录
        </div>
      </form>
      <SiteFooter :config="siteConfig" :show-brand="false" />
    </main>
  </div>
  <div v-else class="workspace">
    <aside class="sidebar" :class="{ expanded: menuOpen }">
      <a href="#overview" class="brand" @click.prevent="navigate('overview')"
        ><span class="brand-icon"><Link2 /></span> LinkFlow
        <span class="brand-dot"></span
      ></a>
      <div class="workspace-label">个人工作空间 <span>PRIVATE</span></div>
      <nav>
        <button
          v-for="item in nav"
          :key="item.id"
          :class="{ active: active === item.id }"
          @click="navigate(item.id)"
        >
          <component :is="item.icon" :size="19" /><span>{{ item.label }}</span
          ><span v-if="active === item.id" class="nav-indicator"></span>
        </button>
      </nav>
      <div class="sidebar-bottom">
        <div class="connection"><span></span> 链接流转，始终可达</div>
        <div class="profile">
          <div class="avatar">{{ username.slice(0, 1).toUpperCase() }}</div>
          <div>
            <strong>{{ username }}</strong
            ><small>管理员</small>
          </div>
          <button
            class="icon-button"
            title="退出登录"
            aria-label="退出登录"
            @click="logout"
          >
            <LogOut :size="17" />
          </button>
        </div>
      </div>
    </aside>
    <button
      v-if="menuOpen"
      class="sidebar-scrim"
      aria-label="关闭菜单"
      @click="menuOpen = false"
    ></button>
    <div class="main-shell">
      <header class="topbar">
        <button
          class="icon-button mobile-menu"
          aria-label="展开菜单"
          @click="menuOpen = !menuOpen"
        >
          <Menu :size="22" /></button
        ><span
          >工作空间 <span class="slash">/</span>
          <strong>{{
            nav.find((item) => item.id === active)?.label
          }}</strong></span
        >
        <div class="topbar-right">
          <span class="live-dot"></span><span>个人管理台</span
          ><span class="top-avatar">{{
            username.slice(0, 1).toUpperCase()
          }}</span>
        </div>
      </header>
      <main class="content">
        <div class="page-heading">
          <div>
            <span class="eyebrow">{{
              active === "overview"
                ? "YOUR LINKS, CONNECTED."
                : active === "qrcodes"
                  ? "SCAN. CONNECT. REPEAT."
                  : active === "statistics"
                    ? "EVERY VISIT TELLS A STORY."
                    : active === "settings"
                      ? "YOUR ACCOUNT."
                      : "A LINK THAT KEEPS UP."
            }}</span>
            <h1>
              {{
                active === "overview"
                  ? "让每一次连接，都有方向。"
                  : active === "links"
                    ? "活链接"
                    : active === "qrcodes"
                      ? "二维码"
                      : active === "statistics"
                        ? "访问统计"
                        : "账号设置"
              }}
            </h1>
            <p>
              {{
                active === "overview"
                  ? "在这里，掌握链接的每一次流转。"
                  : active === "links"
                    ? "一个固定入口，随时更新它的下一站。"
                    : active === "qrcodes"
                      ? "扫码入口不变，绑定内容灵活调整。"
                      : active === "statistics"
                        ? "了解访问来源，发现连接背后的变化。"
                        : "管理登录凭证，保护你的工作空间。"
              }}
            </p>
          </div>
          <div class="heading-actions">
            <button
              v-if="active !== 'settings'"
              class="icon-button bordered"
              :disabled="loading"
              title="刷新"
              aria-label="刷新"
              @click="refresh"
            >
              <RefreshCw :size="18" :class="{ spin: loading }" /></button
            ><button
              v-if="active === 'overview' || active === 'links'"
              class="primary"
              @click="editLink()"
            >
              <Plus :size="18" /> 创建链接</button
            ><button
              v-if="active === 'qrcodes'"
              class="primary"
              @click="editQR()"
            >
              <Plus :size="18" /> 创建二维码
            </button>
          </div>
        </div>

        <template v-if="active === 'overview' || active === 'statistics'">
          <div v-if="active === 'statistics'" class="filter-card">
            <div class="scope-pill">
              <BarChart3 :size="16" />{{ statsLabel
              }}<button
                v-if="statsLink || statsQR"
                class="icon-button"
                title="清除统计筛选"
                @click="showStats()"
              >
                <X :size="14" />
              </button>
            </div>
            <div class="date-filters">
              <label
                >开始<input
                  v-model="startDate"
                  type="date"
                  aria-label="统计开始日期" /></label
              ><span>—</span
              ><label
                >结束<input
                  v-model="endDate"
                  type="date"
                  aria-label="统计结束日期" /></label
              ><button
                class="secondary"
                @click="
                  statsPage = 1;
                  loadStats().catch(fail);
                "
              >
                查询
              </button>
            </div>
          </div>
          <div class="metrics">
            <div class="metric">
              <div>
                <span>访问次数</span
                ><span class="metric-icon mint"
                  ><ArrowUpRight :size="20"
                /></span>
              </div>
              <strong>{{ formatNumber(stats?.pv) }}</strong
              ><small>{{ startDate }} — {{ endDate }}</small>
            </div>
            <div class="metric">
              <div>
                <span>独立访客 · 估算</span
                ><span class="metric-icon blue"><BarChart3 :size="20" /></span>
              </div>
              <strong>{{ formatNumber(stats?.uv) }}</strong
              ><small>当前范围内去重访客</small>
            </div>
            <div class="metric">
              <div>
                <span>活链接总数</span
                ><span class="metric-icon violet"><Link2 :size="20" /></span>
              </div>
              <strong>{{ formatNumber(stats?.link_count) }}</strong
              ><small>未删除的全部链接</small>
            </div>
            <div class="metric">
              <div>
                <span>二维码总数</span
                ><span class="metric-icon sand"><QrCode :size="20" /></span>
              </div>
              <strong>{{ formatNumber(stats?.qr_count) }}</strong
              ><small>动态与静态二维码</small>
            </div>
          </div>
          <section class="panel chart-panel">
            <div class="panel-heading">
              <div>
                <h2>访问趋势</h2>
                <p>每一次访问，都在这里留下轨迹</p>
              </div>
              <div class="chart-legend">
                <span class="legend-pv"></span>访问次数<span
                  class="legend-uv"
                ></span
                >独立访客
              </div>
            </div>
            <div class="chart-wrapper">
              <svg
                viewBox="0 0 900 220"
                role="img"
                :aria-label="`访问趋势，当前范围 ${stats?.pv || 0} 次访问`"
              >
                <defs>
                  <linearGradient id="chart-fill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stop-color="#0d9488" stop-opacity=".17" />
                    <stop offset="100%" stop-color="#0d9488" stop-opacity="0" />
                  </linearGradient>
                </defs>
                <g v-for="step in [0, 1, 2, 3]" :key="step">
                  <line
                    x1="30"
                    x2="870"
                    :y1="40 + step * 48.3"
                    :y2="40 + step * 48.3"
                    stroke="#edf1f4"
                    stroke-dasharray="4 5"
                  />
                  <text
                    x="4"
                    :y="44 + step * 48.3"
                    fill="#94a3b8"
                    font-size="10"
                  >
                    {{ Math.round(maxTrend * (1 - step / 3)) }}
                  </text>
                </g>
                <polygon
                  :points="`30,185 ${points('pv')} 870,185`"
                  fill="url(#chart-fill)"
                />
                <polyline
                  :points="points('pv')"
                  fill="none"
                  stroke="#0d9488"
                  stroke-width="2.5"
                  stroke-linejoin="round"
                />
                <polyline
                  :points="points('uv')"
                  fill="none"
                  stroke="#a5b4fc"
                  stroke-width="2"
                  stroke-dasharray="5 4"
                />
                <text x="30" y="214" fill="#94a3b8" font-size="11">
                  {{ startDate }}
                </text>
                <text
                  x="870"
                  y="214"
                  text-anchor="end"
                  fill="#94a3b8"
                  font-size="11"
                >
                  {{ endDate }}
                </text>
              </svg>
            </div>
            <div v-if="!stats?.pv" class="chart-empty">
              还没有访问记录。发布链接或二维码，开启第一次连接。
            </div>
          </section>
        </template>

        <template v-if="active === 'overview' || active === 'links'">
          <section class="panel list-panel">
            <div class="panel-heading">
              <div>
                <h2>
                  {{ active === "overview" ? "最近创建的链接" : "全部链接" }}
                  <span class="count-badge">{{ linkTotal }}</span>
                </h2>
                <p v-if="active === 'overview'">固定的入口，流动的可能</p>
              </div>
              <button
                v-if="active === 'overview'"
                class="text-button"
                @click="navigate('links')"
              >
                查看全部 <ArrowRight :size="15" />
              </button>
            </div>
            <div v-if="active === 'links'" class="list-toolbar">
              <div class="search-box">
                <Search :size="17" /><input
                  v-model="search"
                  placeholder="搜索标题、短码、目标或备注"
                  aria-label="搜索链接"
                />
              </div>
              <select v-model="linkStatus" aria-label="链接状态">
                <option value="">全部状态</option>
                <option
                  v-for="key in [
                    'active',
                    'disabled',
                    'scheduled',
                    'expired',
                    'exhausted',
                  ]"
                  :key="key"
                  :value="key"
                >
                  {{ statusText[key] }}
                </option>
              </select>
            </div>
            <div v-if="selected.length && active === 'links'" class="batch-bar">
              <span>已选 {{ selected.length }} 项（可跨页，最多 200 项）</span
              ><button @click="batchAction('enable')" :disabled="busy">
                启用</button
              ><button @click="batchAction('disable')" :disabled="busy">
                停用</button
              ><button
                class="danger-text"
                @click="batchAction('delete')"
                :disabled="busy"
              >
                删除</button
              ><button @click="selected = []">清空</button>
            </div>
            <div class="table-wrapper">
              <table class="link-table">
                <thead>
                  <tr>
                    <th v-if="active === 'links'" class="checkbox-cell">
                      <input
                        type="checkbox"
                        :checked="allSelected"
                        aria-label="选择本页链接"
                        @change="selectAll"
                      />
                    </th>
                    <th>链接名称 / 目标地址</th>
                    <th>固定短链接</th>
                    <th>状态</th>
                    <th>访问次数</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr
                    v-for="link in active === 'overview'
                      ? links.slice(0, 5)
                      : links"
                    :key="link.id"
                  >
                    <td v-if="active === 'links'" class="checkbox-cell">
                      <input
                        v-model="selected"
                        :value="link.id"
                        type="checkbox"
                        :aria-label="`选择 ${link.title}`"
                      />
                    </td>
                    <td class="title-cell">
                      <div class="entity-icon"><Link2 :size="19" /></div>
                      <div>
                        <button class="entity-title" @click="detailLink(link)">
                          {{ link.title }}</button
                        ><a
                          :href="link.target_url"
                          target="_blank"
                          rel="noopener noreferrer"
                          class="target-url"
                          >{{ link.target_url }}</a
                        ><small v-if="link.note" class="entity-note">{{
                          link.note
                        }}</small>
                      </div>
                    </td>
                    <td>
                      <div class="copy-link">
                        <span>{{
                          link.short_url.replace(/^https?:\/\//, "")
                        }}</span
                        ><button
                          class="icon-button"
                          title="复制短链接"
                          :aria-label="`复制 ${link.title}`"
                          @click="copy(link.short_url)"
                        >
                          <Copy :size="14" />
                        </button>
                      </div>
                    </td>
                    <td>
                      <span class="status" :class="link.status"
                        ><i></i>{{ statusText[link.status] }}</span
                      >
                    </td>
                    <td>
                      <strong class="visit-number">{{
                        formatNumber(link.visit_count)
                      }}</strong
                      ><small v-if="link.max_visits" class="quota"
                        >/ {{ formatNumber(link.max_visits) }}</small
                      >
                    </td>
                    <td>
                      <div class="row-actions">
                        <button
                          class="icon-button"
                          title="编辑链接"
                          :aria-label="`编辑 ${link.title}`"
                          @click="editLink(link)"
                        >
                          <Pencil :size="16" /></button
                        ><button
                          class="icon-button"
                          title="访问统计"
                          @click="showStats('link', link)"
                        >
                          <BarChart3 :size="16" />
                        </button>
                        <details v-if="active === 'links'" class="action-menu">
                          <summary
                            class="icon-button"
                            aria-label="更多链接操作"
                          >
                            <MoreHorizontal :size="17" />
                          </summary>
                          <div>
                            <button @click="detailLink(link)">
                              详情与二维码</button
                            ><button
                              @click="
                                batchAction(
                                  link.enabled ? 'disable' : 'enable',
                                  [link.id],
                                )
                              "
                            >
                              {{ link.enabled ? "停用" : "启用" }}</button
                            ><button
                              class="danger-text"
                              @click="batchAction('delete', [link.id])"
                            >
                              删除链接
                            </button>
                          </div>
                        </details>
                      </div>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div v-if="!links.length" class="empty-state">
              <div><Link2 :size="28" /></div>
              <h3>
                {{
                  search || linkStatus
                    ? "没有找到匹配的链接"
                    : "从第一个链接开始"
                }}
              </h3>
              <p>
                {{
                  search || linkStatus
                    ? "换个关键词或调整筛选条件试试。"
                    : "创建固定入口，之后随时调整它指向的网址。"
                }}
              </p>
              <button
                v-if="!search && !linkStatus"
                class="secondary"
                @click="editLink()"
              >
                <Plus :size="16" /> 创建链接
              </button>
            </div>
            <div v-if="active === 'links'" class="pagination">
              <span>共 {{ linkTotal }} 项 · 第 {{ page }} 页</span>
              <div>
                <button
                  class="icon-button bordered"
                  :disabled="page === 1 || loading"
                  aria-label="上一页"
                  @click="page--"
                >
                  <ChevronLeft :size="17" /></button
                ><button
                  class="icon-button bordered"
                  :disabled="page * 20 >= linkTotal || loading"
                  aria-label="下一页"
                  @click="page++"
                >
                  <ChevronRight :size="17" />
                </button>
              </div>
            </div>
          </section>
          <div v-if="active === 'overview'" class="overview-bottom">
            <div class="quick-card">
              <span class="metric-icon mint"><QrCode :size="23" /></span>
              <div>
                <h3>一个二维码，连接每一种可能</h3>
                <p>更换绑定链接，已发布的二维码依然可用。</p>
              </div>
              <button class="text-button" @click="navigate('qrcodes')">
                管理二维码 <ArrowRight :size="16" />
              </button>
            </div>
            <div class="note-card">
              <ShieldCheck :size="20" />
              <p>公开入口无需登录。短码一经创建永久保留，改址不影响原入口。</p>
            </div>
          </div>
        </template>

        <template v-if="active === 'qrcodes'">
          <div class="qr-info">
            <QrCode :size="21" /><span
              ><strong>动态码可换绑，静态码内容固定。</strong> 配色和 Logo
              可以调整；旧版动态二维码始终使用原入口。</span
            >
          </div>
          <section class="panel">
            <div class="list-toolbar">
              <div class="search-box">
                <Search :size="17" /><input
                  v-model="search"
                  placeholder="搜索二维码标题、编号或备注"
                  aria-label="搜索二维码"
                />
              </div>
              <select v-model="qrKind" aria-label="二维码类型">
                <option value="">全部类型</option>
                <option value="dynamic">动态二维码</option>
                <option value="static">静态二维码</option></select
              ><label class="select-page"
                ><input
                  type="checkbox"
                  :checked="allSelected"
                  @change="selectAll"
                />选择本页</label
              >
            </div>
            <div v-if="selected.length" class="batch-bar">
              <span>已选 {{ selected.length }} 项</span
              ><button @click="batchAction('enable')" :disabled="busy">
                启用动态码</button
              ><button @click="batchAction('disable')" :disabled="busy">
                停用动态码</button
              ><button
                class="danger-text"
                @click="batchAction('delete')"
                :disabled="busy"
              >
                删除</button
              ><button @click="selected = []">清空</button>
            </div>
            <div class="qr-grid">
              <article v-for="qr in qrs" :key="qr.id" class="qr-card">
                <div class="qr-card-top">
                  <input
                    v-model="selected"
                    :value="qr.id"
                    type="checkbox"
                    :aria-label="`选择 ${qr.title}`"
                  /><span class="type-badge" :class="qr.kind">{{
                    qr.kind === "dynamic" ? "动态二维码" : "静态二维码"
                  }}</span
                  ><span
                    v-if="qr.kind === 'dynamic' && !qr.enabled"
                    class="status disabled"
                    >已停用</span
                  ><button
                    class="icon-button"
                    :aria-label="`编辑二维码 ${qr.title}`"
                    title="编辑外观"
                    @click="editQR(qr)"
                  >
                    <Pencil :size="16" />
                  </button>
                </div>
                <button
                  class="qr-thumbnail"
                  :aria-label="`预览 ${qr.title}`"
                  @click="openPreview(qr)"
                >
                  <img
                    :src="`/api/v1/qrcodes/${qr.id}/image?size=512&v=${qr.updated_at}`"
                    :alt="qr.title"
                    loading="lazy"
                  />
                </button>
                <h3>{{ qr.title }}</h3>
                <p class="qr-binding">
                  {{
                    qr.kind === "dynamic"
                      ? "绑定：" + (qr.link_title || "链接不可用")
                      : qr.content_type === "url"
                        ? qr.content
                        : "纯文本 · " + qr.content
                  }}
                </p>
                <p
                  v-if="qr.kind === 'dynamic' && qr.link_status !== 'active'"
                  class="binding-warning"
                >
                  绑定链接：{{ statusText[qr.link_status || "deleted"] }}
                </p>
                <div class="qr-card-actions">
                  <button class="text-button" @click="openPreview(qr)">
                    <ArrowDownToLine :size="15" /> 预览 / 下载</button
                  ><button
                    v-if="qr.kind === 'dynamic'"
                    class="text-button"
                    @click="openBinding(qr)"
                  >
                    <RefreshCw :size="14" /> 换绑</button
                  ><button
                    v-if="qr.kind === 'dynamic'"
                    class="icon-button"
                    title="二维码统计"
                    @click="showStats('qr', qr)"
                  >
                    <BarChart3 :size="16" />
                  </button>
                </div>
              </article>
            </div>
            <div v-if="!qrs.length" class="empty-state">
              <div><QrCode :size="28" /></div>
              <h3>这里还没有二维码</h3>
              <p>为链接创建动态码，或把网址和文本制作成静态码。</p>
              <button class="secondary" @click="editQR()">
                <Plus :size="16" /> 创建二维码
              </button>
            </div>
            <div class="pagination">
              <span>共 {{ qrTotal }} 项 · 第 {{ page }} 页</span>
              <div>
                <button
                  class="icon-button bordered"
                  :disabled="page === 1"
                  aria-label="上一页"
                  @click="page--"
                >
                  <ChevronLeft :size="17" /></button
                ><button
                  class="icon-button bordered"
                  :disabled="page * 20 >= qrTotal"
                  aria-label="下一页"
                  @click="page++"
                >
                  <ChevronRight :size="17" />
                </button>
              </div>
            </div>
          </section>
        </template>

        <template v-if="active === 'statistics' && stats">
          <div class="distribution-grid">
            <section
              v-for="group in [
                { title: '访问来源', items: stats.sources },
                { title: '浏览器', items: stats.browsers },
                { title: '操作系统', items: stats.systems },
                { title: '设备类型', items: stats.devices },
              ]"
              :key="group.title"
              class="panel distribution"
            >
              <h2>{{ group.title }}</h2>
              <div
                v-for="item in group.items"
                :key="item.name"
                class="distribution-row"
              >
                <div>
                  <span>{{ item.name }}</span
                  ><strong>{{ formatNumber(item.count) }}</strong>
                </div>
                <div class="bar-track">
                  <span
                    :style="{
                      width:
                        (item.count / distributionMax(group.items)) * 100 + '%',
                    }"
                  ></span>
                </div>
              </div>
              <p v-if="!group.items.length" class="muted">暂无访问记录</p>
            </section>
          </div>
          <section class="panel">
            <div class="panel-heading">
              <h2>访问明细</h2>
              <span class="muted">一次请求，一条记录</span>
            </div>
            <div class="table-wrapper">
              <table>
                <thead>
                  <tr>
                    <th>访问时间 · 北京时间</th>
                    <th>链接 / 二维码</th>
                    <th>来源</th>
                    <th>浏览器 / 系统</th>
                    <th>设备</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="event in stats.events" :key="event.id">
                    <td>{{ formatTime(event.visited_at) }}</td>
                    <td>
                      #{{ event.link_id }}
                      <span v-if="event.qr_id" class="muted"
                        >/ 二维码 #{{ event.qr_id }}</span
                      ><span v-else class="muted">/ 直接访问</span>
                    </td>
                    <td>{{ event.source }}</td>
                    <td>{{ event.browser }} / {{ event.os }}</td>
                    <td>{{ event.device }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div v-if="!stats.events.length" class="empty-state compact">
              当前范围暂无访问记录
            </div>
            <div class="pagination">
              <span>共 {{ stats.total }} 条 · 第 {{ statsPage }} 页</span>
              <div>
                <button
                  class="icon-button bordered"
                  :disabled="statsPage === 1"
                  aria-label="上一页访问记录"
                  @click="changeStatsPage(-1)"
                >
                  <ChevronLeft :size="17" /></button
                ><button
                  class="icon-button bordered"
                  :disabled="statsPage * 30 >= stats.total"
                  aria-label="下一页访问记录"
                  @click="changeStatsPage(1)"
                >
                  <ChevronRight :size="17" />
                </button>
              </div>
            </div>
          </section>
          <div class="analytics-note">
            <ShieldCheck :size="19" />
            <p>
              访问次数按获准跳转并提交事务的 GET
              请求计数，包含可能的微信预取、机器人和重试。UV
              基于网络地址与浏览器信息估算，不代表精确人数。扫码同时归属二维码与当时绑定的链接，全站只计一次；静态二维码没有后台访问统计。
            </p>
          </div>
        </template>

        <template v-if="active === 'settings'"
          ><div class="settings-grid">
            <section class="panel settings-panel">
              <h2>修改登录密码</h2>
              <p class="muted">修改后所有会话将退出，需要重新登录。</p>
              <form @submit.prevent="changePassword">
                <label
                  >当前密码<input
                    v-model="passwordForm.current_password"
                    type="password"
                    required
                    maxlength="256"
                    autocomplete="current-password" /></label
                ><label
                  >新密码<input
                    v-model="passwordForm.new_password"
                    type="password"
                    required
                    minlength="12"
                    maxlength="256"
                    placeholder="至少 12 个字符"
                    autocomplete="new-password" /></label
                ><label
                  >确认新密码<input
                    v-model="passwordForm.confirm_password"
                    type="password"
                    required
                    minlength="12"
                    maxlength="256"
                    autocomplete="new-password" /></label
                ><button class="primary" :disabled="busy">保存新密码</button>
              </form>
            </section>
            <section class="panel settings-panel">
              <span class="metric-icon mint"><ShieldCheck :size="25" /></span>
              <h2>工作空间信息</h2>
              <dl>
                <dt>当前账号</dt>
                <dd>{{ username }}</dd>
                <dt>公开入口域名</dt>
                <dd class="break-all">{{ baseURL }}</dd>
                <dt>时区</dt>
                <dd>Asia/Shanghai · 北京时间</dd>
                <dt>应用版本</dt>
                <dd>1.0.0</dd>
              </dl>
              <p class="muted">
                域名和数据库连接在部署配置中管理。保留域名、数据库与 Logo
                文件备份，让公开入口长期可用。
              </p>
            </section>
          </div></template
        >
        <SiteFooter :config="siteConfig" />
      </main>
    </div>
  </div>

  <dialog
    v-if="modal"
    ref="dialog"
    :class="{ 'wide-dialog': modal === 'detail' }"
    @cancel="closeModal"
    @close="modal = null"
    @click="
      (event) => {
        if (event.target === dialog) closeModal();
      }
    "
  >
    <div class="dialog-inner">
      <div class="dialog-heading">
        <div>
          <span class="eyebrow">{{
            modal === "link"
              ? "LIVE LINK"
              : modal === "detail"
                ? "LINK DETAILS"
                : "QR CODE"
          }}</span>
          <h2>
            {{
              modal === "link"
                ? editingId
                  ? "编辑链接"
                  : "创建活链接"
                : modal === "qr"
                  ? editingId
                    ? "编辑二维码外观"
                    : "创建二维码"
                  : modal === "preview"
                    ? "二维码预览"
                    : modal === "rebind"
                      ? "更换绑定链接"
                      : "链接详情"
            }}
          </h2>
        </div>
        <button class="icon-button" aria-label="关闭弹窗" @click="closeModal">
          <X :size="20" />
        </button>
      </div>
      <form v-if="modal === 'link'" @submit.prevent="saveLink">
        <label
          >链接名称<input
            v-model="linkForm.title"
            required
            maxlength="120"
            placeholder="例如：产品资料入口" /></label
        ><label
          >目标网址<input
            v-model="linkForm.target_url"
            type="url"
            required
            maxlength="4096"
            placeholder="https://example.com" /></label
        ><label v-if="!editingId"
          >自定义短码 <span class="muted">可选，留空自动生成</span>
          <div class="input-prefix">
            <span>/s/</span
            ><input
              v-model="linkForm.code"
              pattern="[a-z0-9_-]{3,64}"
              maxlength="64"
              placeholder="product-guide"
            /></div
        ></label>
        <p v-else class="form-note">
          固定入口：{{ baseURL }}/s/{{ linkForm.code }} · 短码不可修改
        </p>
        <div class="form-row">
          <label
            >重定向方式<select v-model="linkForm.redirect_type">
              <option :value="302">302 · 临时跳转（推荐）</option>
              <option :value="307">307 · 临时跳转</option>
            </select></label
          ><label
            >累计访问次数上限<input
              v-model.number="linkForm.max_visits"
              type="number"
              min="1"
              max="1000000000000"
              placeholder="留空不限制"
          /></label>
        </div>
        <div class="form-row">
          <label
            >开始时间 · 北京时间<input
              v-model="linkForm.starts_at"
              type="datetime-local" /></label
          ><label
            >到期时间 · 北京时间<input
              v-model="linkForm.expires_at"
              type="datetime-local"
          /></label>
        </div>
        <p class="form-note">
          时间留空则不限制；额度由该链接和所有绑定二维码共用。
        </p>
        <label
          >备注<textarea
            v-model="linkForm.note"
            maxlength="2000"
            rows="2"
            placeholder="仅在管理后台显示"
          ></textarea></label
        ><label class="check-label"
          ><input v-model="linkForm.enabled" type="checkbox" />启用链接</label
        >
        <div class="dialog-actions">
          <button type="button" class="secondary" @click="closeModal">
            取消</button
          ><button class="primary" :disabled="busy">
            <LoaderCircle v-if="busy" class="spin" :size="16" />{{
              editingId ? "保存修改" : "创建链接"
            }}
          </button>
        </div>
      </form>
      <form v-if="modal === 'qr'" @submit.prevent="saveQR">
        <div v-if="!editingId" class="segmented">
          <button
            type="button"
            :class="{ selected: qrForm.kind === 'dynamic' }"
            @click="qrForm.kind = 'dynamic'"
          >
            动态二维码</button
          ><button
            type="button"
            :class="{ selected: qrForm.kind === 'static' }"
            @click="qrForm.kind = 'static'"
          >
            静态二维码
          </button>
        </div>
        <label
          >二维码名称<input
            v-model="qrForm.title"
            required
            maxlength="120"
            placeholder="例如：宣传册封底" /></label
        ><template v-if="!editingId && qrForm.kind === 'dynamic'"
          ><label
            >绑定已有链接
            <div class="inline-search">
              <input
                v-model="bindingSearch"
                placeholder="按名称或短码搜索链接"
                @keydown.enter.prevent="searchBindings"
              /><button type="button" class="secondary" @click="searchBindings">
                <Search :size="16" />
              </button>
            </div>
            <select v-model="qrForm.link_id" required>
              <option :value="null" disabled>请选择要绑定的链接</option>
              <option
                v-for="link in bindingOptions"
                :key="link.id"
                :value="link.id"
              >
                {{ link.title }} · /s/{{ link.code }} ·
                {{ statusText[link.status] }}
              </option>
            </select></label
          ><button
            type="button"
            class="text-button"
            @click="editLink(undefined, true)"
          >
            <Plus :size="15" /> 新建链接并生成二维码
          </button></template
        ><template v-if="!editingId && qrForm.kind === 'static'"
          ><label
            >内容类型<select v-model="qrForm.content_type">
              <option value="url">网址</option>
              <option value="text">纯文本</option>
            </select></label
          ><label
            >固定内容<textarea
              v-model="qrForm.content"
              required
              maxlength="4096"
              rows="3"
              placeholder="输入网址或纯文本，保存后不可修改"
            ></textarea>
          </label>
          <p class="form-note">
            静态内容无法修改，也无法通过后台停用或统计访问。
          </p></template
        >
        <p v-if="editingId" class="form-note">
          此处仅修改名称和外观。动态码的换绑请使用“换绑”操作；静态码内容不可修改。
        </p>
        <div class="form-row colors">
          <label
            >前景色
            <div>
              <input v-model="qrForm.foreground" type="color" /><span>{{
                qrForm.foreground
              }}</span>
            </div></label
          ><label
            >背景色
            <div>
              <input v-model="qrForm.background" type="color" /><span>{{
                qrForm.background
              }}</span>
            </div></label
          >
        </div>
        <label
          >中心 Logo <span class="muted">可选，PNG/JPEG，不超过 2 MiB</span
          ><input
            type="file"
            accept="image/png,image/jpeg"
            :disabled="busy"
            @change="uploadLogo"
        /></label>
        <div v-if="qrForm.logo_id" class="logo-attached">
          <Check :size="16" /> 已附加 Logo<button
            type="button"
            class="text-button"
            @click="qrForm.logo_id = null"
          >
            移除
          </button>
        </div>
        <p class="form-note">
          保持深色前景、浅色背景。Logo
          自动限制大小并提高纠错等级；发布前请用手机实际扫码。
        </p>
        <label
          >备注<textarea
            v-model="qrForm.note"
            maxlength="2000"
            rows="2"
          ></textarea></label
        ><label v-if="qrForm.kind === 'dynamic'" class="check-label"
          ><input v-model="qrForm.enabled" type="checkbox" />启用二维码</label
        >
        <div class="dialog-actions">
          <button type="button" class="secondary" @click="closeModal">
            取消</button
          ><button class="primary" :disabled="busy">
            <LoaderCircle v-if="busy" class="spin" :size="16" /> 保存二维码
          </button>
        </div>
      </form>
      <div v-if="modal === 'preview' && preview" class="preview-body">
        <span class="type-badge" :class="preview.kind">{{
          preview.kind === "dynamic"
            ? "动态二维码 · 入口固定，可换绑"
            : "静态二维码 · 内容固定"
        }}</span>
        <div class="large-qr">
          <img
            :src="previewURL"
            :alt="preview.title"
            @error="notify('二维码预览失败，请检查登录状态或 Logo 文件', true)"
          />
        </div>
        <h3>{{ preview.title }}</h3>
        <div v-if="preview.public_url" class="preview-url">
          <span>{{ preview.public_url }}</span
          ><button
            class="icon-button"
            title="复制二维码入口"
            @click="copy(preview.public_url)"
          >
            <Copy :size="16" />
          </button>
        </div>
        <p v-else class="static-content">{{ preview.content }}</p>
        <p v-if="preview.kind === 'dynamic'" class="muted">
          当前绑定：{{ preview.link_title }} ·
          {{ statusText[preview.link_status || "deleted"] }}
        </p>
        <p class="form-note">
          微信内可长按上方图片保存。换绑和改址后，已发布图片继续有效。
        </p>
        <label class="export-size"
          >导出尺寸<select v-model="exportSize">
            <option :value="512">约 512 px</option>
            <option :value="1024">约 1024 px</option>
            <option :value="2048">约 2048 px</option>
          </select></label
        >
        <div class="download-actions">
          <button class="primary" :disabled="busy" @click="downloadQR('png')">
            <ArrowDownToLine :size="17" />下载 PNG</button
          ><button
            class="secondary"
            :disabled="busy"
            @click="downloadQR('svg')"
          >
            <ArrowDownToLine :size="17" />下载 SVG
          </button>
        </div>
        <div class="preview-secondary">
          <button class="text-button" @click="editQR(preview)">编辑外观</button
          ><button
            v-if="preview.kind === 'dynamic'"
            class="text-button"
            @click="openBinding(preview)"
          >
            更换绑定</button
          ><button
            v-if="preview.kind === 'dynamic'"
            class="text-button"
            @click="showStats('qr', preview)"
          >
            访问统计
          </button>
        </div>
        <details v-if="history.length" class="history-details">
          <summary>最近操作记录</summary>
          <div
            v-for="item in history.slice(0, 10)"
            :key="item.id"
            class="history-row"
          >
            <small>{{ formatTime(item.created_at) }} · {{ item.action }}</small>
            <p v-if="item.action === 'rebind'">
              链接 #{{ item.before }} → #{{ item.after }}
            </p>
          </div>
        </details>
      </div>
      <form v-if="modal === 'rebind' && rebindQR" @submit.prevent="saveBinding">
        <div class="qr-info">
          <RefreshCw :size="20" /><span
            >更换后仍使用原二维码入口，历史访问记录保持原来的归属。</span
          >
        </div>
        <h3>{{ rebindQR.title }}</h3>
        <p class="muted">当前绑定：{{ rebindQR.link_title }}</p>
        <label
          >搜索链接
          <div class="inline-search">
            <input
              v-model="bindingSearch"
              placeholder="输入名称或短码"
              @keydown.enter.prevent="searchBindings"
            /><button type="button" class="secondary" @click="searchBindings">
              <Search :size="16" />
            </button></div></label
        ><label
          >新绑定链接<select v-model="bindingId" required>
            <option :value="null" disabled>请选择链接</option>
            <option
              v-for="link in bindingOptions"
              :key="link.id"
              :value="link.id"
            >
              {{ link.title }} · /s/{{ link.code }} ·
              {{ statusText[link.status] }}
            </option>
          </select></label
        >
        <p class="form-note">
          更换后继承新链接的启停、有效期和剩余额度，不转移历史用量。
        </p>
        <div class="dialog-actions">
          <button type="button" class="secondary" @click="closeModal">
            取消</button
          ><button class="primary" :disabled="busy || !bindingId">
            确认换绑
          </button>
        </div>
      </form>
      <div v-if="modal === 'detail' && detail" class="detail-body">
        <h3>{{ detail.title }}</h3>
        <div class="detail-url">
          <a :href="detail.short_url" target="_blank" rel="noopener noreferrer"
            >{{ detail.short_url }} <ExternalLink :size="14" /></a
          ><button
            class="icon-button"
            title="复制链接"
            @click="copy(detail.short_url)"
          >
            <Copy :size="17" />
          </button>
        </div>
        <dl>
          <dt>目标网址</dt>
          <dd class="break-all">{{ detail.target_url }}</dd>
          <dt>状态 / 跳转方式</dt>
          <dd>{{ statusText[detail.status] }} / {{ detail.redirect_type }}</dd>
          <dt>生效时间</dt>
          <dd>
            {{ detail.starts_at ? formatTime(detail.starts_at) : "立即生效" }}
          </dd>
          <dt>到期时间</dt>
          <dd>{{ formatTime(detail.expires_at) }}</dd>
          <dt>累计访问 / 上限</dt>
          <dd>{{ detail.visit_count }} / {{ detail.max_visits || "不限" }}</dd>
          <dt>备注</dt>
          <dd>{{ detail.note || "—" }}</dd>
        </dl>
        <div class="detail-buttons">
          <button class="secondary" @click="editLink(detail)">
            <Pencil :size="15" />编辑链接</button
          ><button class="secondary" @click="showStats('link', detail)">
            <BarChart3 :size="15" />访问统计
          </button>
        </div>
        <h3>
          关联动态二维码
          <span class="count-badge">{{ detail.qrcodes?.length }}</span>
        </h3>
        <div class="bound-list">
          <button
            v-for="qr in detail.qrcodes"
            :key="qr.id"
            @click="openPreview(qr)"
          >
            <img
              :src="`/api/v1/qrcodes/${qr.id}/image?size=512`"
              alt=""
            /><span>{{ qr.title }}</span
            ><ArrowRight :size="16" />
          </button>
        </div>
        <h3>目标变更与操作记录</h3>
        <div v-for="item in history" :key="item.id" class="history-row">
          <small>{{ formatTime(item.created_at) }} · {{ item.action }}</small>
          <p v-if="item.before" class="break-all">{{ item.before }}</p>
          <p v-if="item.after" class="break-all">→ {{ item.after }}</p>
        </div>
      </div>
    </div>
  </dialog>
  <Transition name="toast"
    ><div
      v-if="toast"
      class="toast-message"
      :class="{ error: toastError }"
      role="status"
    >
      <X v-if="toastError" :size="18" /><Check v-else :size="18" />{{ toast }}
    </div></Transition
  >
</template>
