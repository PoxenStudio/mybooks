<template>
  <v-container fluid class="toolbox-page pa-4">
    <v-row class="mb-3" align="center">
      <v-col cols="12" sm>
        <div class="d-flex align-center">
          <span class="text-h5 font-weight-bold text-no-wrap">{{
            $t("toolbox.pageTitle")
          }}</span>
          <v-btn
            icon
            size="small"
            class="ml-1"
            :title="$t('toolbox.search')"
            variant="text"
            @click="toggleToolSearch"
          >
            <v-icon size="small">{{
              toolSearchOpen ? "mdi-close" : "mdi-magnify"
            }}</v-icon>
          </v-btn>
          <v-text-field
            v-if="toolSearchOpen"
            v-model="toolKeyword"
            class="ml-2 tool-search-field"
            density="compact"
            variant="outlined"
            hide-details
            clearable
            autofocus
            prepend-inner-icon="mdi-magnify"
            :placeholder="$t('toolbox.searchPlaceholder')"
          ></v-text-field>
        </div>
        <div class="text-caption mt-1">{{ $t("toolbox.pageSubtitle") }}</div>
      </v-col>
      <v-col cols="12" sm="auto">
        <v-btn variant="text" @click="fetchAll" :loading="loading">
          <v-icon start>mdi-refresh</v-icon>{{ $t("toolbox.refresh") }}
        </v-btn>
        <v-btn v-if="devMode" color="primary" class="ml-2" @click="installDialog = true">
          <v-icon start>mdi-upload</v-icon>{{ $t("toolbox.installFromZip") }}
        </v-btn>
      </v-col>
    </v-row>

    <v-alert v-if="error" type="error" density="compact" class="mb-4">{{
      error
    }}</v-alert>

    <v-row v-if="loading" justify="center" class="py-10">
      <v-progress-circular indeterminate color="primary" size="48" />
    </v-row>

    <v-row
      v-else-if="filteredTools.length === 0"
      justify="center"
      class="py-10"
    >
      <v-col cols="auto" class="text-center text-medium-emphasis">{{
        visibleTools.length === 0
          ? $t("toolbox.noTools")
          : $t("toolbox.searchEmpty")
      }}</v-col>
    </v-row>

    <v-row v-else>
      <v-col v-for="tool in filteredTools" :key="tool.id" cols="12" md="4">
        <v-card
          class="tool-card pa-2 d-flex flex-column"
          :class="{ 'tool-card--error': tool.status === 'error' }"
          rounded="xl"
          variant="outlined"
          @click="goToTool(tool)"
        >
          <v-btn
            icon
            size="small"
            class="pin-badge"
            :title="$t(isPinned(tool) ? 'toolbox.unpin' : 'toolbox.pin')"
            @click.stop="togglePin(tool)"
            variant="text"
          >
            <v-icon
              :class="isPinned(tool) ? 'text-primary' : 'text-medium-emphasis'"
            >
              {{ isPinned(tool) ? "mdi-pin-outline" : "mdi-pin-off-outline" }}
            </v-icon>
          </v-btn>
          <v-card-text class="d-flex flex-column flex-grow-1">
            <div class="d-flex align-center mb-3">
              <v-avatar size="56" rounded="lg" class="mr-3">
                <v-img
                  :src="`/get/tool/${tool.id}/icon`"
                  :alt="tool.name"
                  cover
                >
                  <template #error>
                    <v-icon size="36" color="primary">mdi-tools</v-icon>
                  </template>
                </v-img>
              </v-avatar>
              <div class="flex-grow-1">
                <div class="text-subtitle-1 font-weight-bold">
                  {{ tool.name }}
                </div>
                <div class="d-flex align-center flex-wrap tool-chips">
                  <v-chip
                    size="x-small"
                    color="primary"
                    variant="outlined"
                    class="mt-1"
                    >v{{ tool.revision }}</v-chip
                  >
                  <v-chip size="x-small" variant="outlined" class="mt-1">{{
                    $t(`toolbox.type.${tool.type}`)
                  }}</v-chip>
                  <v-chip
                    v-if="tool.type !== 'builtin'"
                    size="x-small"
                    variant="outlined"
                    class="mt-1"
                    >{{ $t(`toolbox.source.${tool.source}`) }}</v-chip
                  >
                  <v-chip
                    v-if="tool.status === 'disabled'"
                    size="x-small"
                    class="mt-1 tool-disabled-chip"
                  >
                    {{ $t("toolbox.status.disabled") }}
                  </v-chip>
                  <v-chip
                    v-if="tool.status === 'error'"
                    size="x-small"
                    color="error"
                    class="mt-1 text-white"
                  >
                    {{ $t("toolbox.status.error") }}
                  </v-chip>
                  <v-chip
                    v-if="tool.pending_restart"
                    size="x-small"
                    color="warning"
                    class="mt-1 text-white"
                  >
                    {{ $t("toolbox.pendingRestart") }}
                  </v-chip>
                </div>
              </div>
            </div>
            <div class="tool-desc text-body-2 text-medium-emphasis mb-3">
              {{ tool.description }}
            </div>
            <div
              v-if="tool.status === 'error'"
              class="d-flex align-center justify-space-between mb-3"
            >
              <span class="text-caption text-error">{{
                $t("toolbox.loadError")
              }}</span>
              <v-btn
                size="x-small"
                variant="text"
                color="error"
                @click.stop="openErrorDialog(tool)"
              >
                {{ $t("toolbox.viewError") }}
              </v-btn>
            </div>
            <div
              class="d-flex justify-space-between align-center text-caption text-medium-emphasis mt-auto mb-2"
            >
              <span
                ><v-icon size="x-small">mdi-account-outline</v-icon>
                {{ tool.author }}</span
              >
              <span v-if="tool.publish_date"
                ><v-icon size="x-small">mdi-calendar-outline</v-icon>
                {{ tool.publish_date }}</span
              >
            </div>

            <v-divider class="mb-2" />
            <div class="d-flex align-center tool-chips" @click.stop>
              <v-switch
                v-if="tool.type === 'tool' && tool.status !== 'error'"
                :model-value="tool.status === 'enabled'"
                density="compact"
                hide-details
                :loading="busyToolId === tool.id"
                :disabled="busyToolId === tool.id"
                @update:model-value="toggleEnabled(tool)"
                class="mt-0 pt-0"
              ></v-switch>
              <v-spacer></v-spacer>
              <v-btn
                v-if="devMode && tool.source === 'dev'"
                size="x-small"
                variant="text"
                @click="openUpdateDialog(tool)"
              >
                <v-icon size="x-small" start>mdi-file-upload-outline</v-icon
                >{{ $t("toolbox.update") }}
              </v-btn>
              <v-btn
                v-if="tool.type === 'tool'"
                size="x-small"
                variant="text"
                color="error"
                :loading="busyToolId === tool.id"
                :disabled="busyToolId === tool.id"
                @click="confirmUninstall(tool)"
              >
                <v-icon size="x-small" start>mdi-delete-outline</v-icon
                >{{ $t("toolbox.uninstall") }}
              </v-btn>
            </div>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>

    <!-- 工具商店：始终展示（开关已移除）。
         商店索引单独异步加载，不阻塞上面的工具列表渲染。 -->
    <v-row class="mt-6 mb-2" align="center">
      <v-col>
        <div class="d-flex align-center">
          <span class="text-h6 font-weight-bold">{{
            $t("toolbox.storeTitle")
          }}</span>
          <v-btn
            icon
            size="small"
            class="ml-1"
            :title="$t('toolbox.search')"
            variant="text"
            @click="toggleStoreSearch"
          >
            <v-icon size="small">{{
              storeSearchOpen ? "mdi-close" : "mdi-magnify"
            }}</v-icon>
          </v-btn>
          <v-btn
            icon
            size="small"
            class="ml-1"
            :title="$t('toolbox.storeRefresh')"
            :loading="storeLoading"
            @click="fetchStore(true)"
            variant="text"
          >
            <v-icon size="small">mdi-refresh</v-icon>
          </v-btn>
          <v-text-field
            v-if="storeSearchOpen"
            v-model="storeKeyword"
            class="ml-2 tool-search-field"
            density="compact"
            variant="outlined"
            hide-details
            clearable
            autofocus
            prepend-inner-icon="mdi-magnify"
            :placeholder="$t('toolbox.searchPlaceholder')"
          ></v-text-field>
        </div>
        <div
          class="text-caption mt-1 store-subtitle"
          v-html="$t('toolbox.storeSubtitle')"
        ></div>
        <div
          class="text-caption mt-1 store-subtitle"
          v-html="$t('toolbox.storeRepoHint')"
        ></div>
      </v-col>
    </v-row>
    <v-row v-if="storeLoading" justify="center" class="py-6">
      <v-progress-circular indeterminate color="primary" size="32" />
    </v-row>
    <v-row
      v-else-if="filteredStoreTools.length === 0"
      justify="center"
      class="py-6"
    >
      <v-col cols="auto" class="text-center text-medium-emphasis">{{
        storeTools.length === 0
          ? $t("toolbox.storeEmpty")
          : $t("toolbox.searchEmpty")
      }}</v-col>
    </v-row>
    <v-row v-else>
      <v-col
        v-for="entry in filteredStoreTools"
        :key="entry.tool_id"
        cols="12"
        md="4"
      >
        <v-card
          class="store-card pa-2 fill-height"
          rounded="xl"
          variant="outlined"
        >
          <v-icon
            v-if="entry.favorite"
            class="store-favorite-badge"
            color="amber-darken-2"
            :title="$t('toolbox.storeFavorite')"
          >
            mdi-star
          </v-icon>
          <v-card-text>
            <div class="d-flex align-center mb-2">
              <v-avatar size="32" class="mr-2" rounded>
                <v-img :src="entry.icon_url" :alt="entry.name" cover>
                  <template v-slot:placeholder>
                    <v-icon>mdi-toolbox-outline</v-icon>
                  </template>
                </v-img>
              </v-avatar>
              <div class="text-subtitle-1 font-weight-bold">
                {{ entry.name }}
              </div>
            </div>
            <div class="tool-desc text-body-2 text-medium-emphasis mb-2">
              {{ entry.description }}
            </div>
            <div class="d-flex align-center justify-space-between">
              <div class="d-flex align-center">
                <v-btn
                  v-if="entry.repo_url"
                  icon
                  size="x-small"
                  class="ml-1"
                  :href="entry.repo_url"
                  target="_blank"
                  rel="noopener noreferrer"
                  variant="text"
                >
                  <v-icon size="small">mdi-link</v-icon>
                </v-btn>
                <span
                  v-if="entry.author"
                  class="text-caption text-medium-emphasis mr-2"
                >
                  <v-icon size="x-small">mdi-account-outline</v-icon>
                  {{ entry.author }}
                </span>
                <v-chip size="x-small" variant="outlined"
                  >v{{ entry.latest_revision }}</v-chip
                >
              </div>
              <v-btn
                size="x-small"
                color="primary"
                :loading="busyToolId === entry.tool_id"
                :disabled="
                  busyToolId === entry.tool_id ||
                  (entry.installed &&
                    entry.installed_revision === entry.latest_revision)
                "
                @click="installFromStore(entry)"
              >
                {{
                  entry.installed
                    ? $t("toolbox.storeUpdate")
                    : $t("toolbox.storeInstall")
                }}
              </v-btn>
            </div>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>

    <!-- 本地上传安装（开发者模式） -->
    <AppDialog
      v-model="installDialog"
      :persistent="false"
      type="action"
      :title="$t('toolbox.installFromZip')"
      max-width="480"
      :dismiss-label="$t('toolbox.cancel')"
      :confirm-text="$t('toolbox.install')"
      :confirm-loading="installing"
      :confirm-disabled="!installFile"
      @confirm="submitInstall"
    >
      <v-file-input
        v-model="installFile"
        accept=".zip,.7z"
        :label="$t('toolbox.selectZip')"
        show-size
      ></v-file-input>
    </AppDialog>

    <!-- 本地上传更新（开发者模式，builtin/tool 均可） -->
    <AppDialog
      v-model="updateDialog"
      :persistent="false"
      type="action"
      :title="
        $t('toolbox.updateTool', { name: updateTarget && updateTarget.name })
      "
      max-width="480"
      :dismiss-label="$t('toolbox.cancel')"
      :confirm-text="$t('toolbox.update')"
      :confirm-loading="updating"
      :confirm-disabled="!updateFile"
      @confirm="submitUpdate"
    >
      <v-file-input
        v-model="updateFile"
        accept=".zip,.7z"
        :label="$t('toolbox.selectZip')"
        show-size
      ></v-file-input>
    </AppDialog>

    <!-- 卸载确认 -->
    <AppDialog
      v-model="uninstallDialog"
      :persistent="false"
      type="confirm"
      :title="$t('toolbox.uninstall')"
      color="deep-orange"
      confirm-dark
      max-width="420"
      :dismiss-label="$t('toolbox.cancel')"
      :confirm-text="$t('toolbox.uninstall')"
      @confirm="doUninstall"
    >
      {{
        $t("toolbox.uninstallConfirm", {
          name: uninstallTarget && uninstallTarget.name,
        })
      }}
    </AppDialog>

    <!-- 工具加载失败详情 -->
    <AppDialog
      v-model="errorDialog"
      :persistent="false"
      type="action"
      :title="
        $t('toolbox.errorDialogTitle', {
          name: errorTarget && errorTarget.name,
        })
      "
      max-width="560"
      :dismiss-label="$t('common.close')"
      hide-footer-button
    >
      <div class="tool-error-detail">
        {{ errorTarget && errorTarget.error }}
      </div>
    </AppDialog>

    <!-- 安装/更新完成后：提示需要重启服务才能生效，询问是否现在重启 -->
    <AppDialog
      v-model="restartDialog"
      :persistent="false"
      type="confirm"
      :title="$t('toolbox.restartRequiredTitle')"
      color="orange-darken-4"
      confirm-dark
      max-width="420"
      :dismiss-label="$t('toolbox.restartLater')"
      :confirm-text="$t('toolbox.restartNow')"
      :confirm-loading="restarting"
      @confirm="doRestartServer"
    >
      {{ $t("toolbox.restartRequiredMessage") }}
    </AppDialog>
  </v-container>
</template>

<script>
import { useHead } from "#app";
const PINNED_TOOLS_KEY = "toolbox_pinned_tools";

// 仅翻译随应用发布的工具，保留外部工具及覆盖版本的清单文案。
const BUILTIN_LABELS = new Map([
  ['author_clean', ['authorClean.title', 'authorClean.description']],
  ['bookbarn_acceptor', ['bookbarnAcceptor.title', 'bookbarnAcceptor.description']],
  ['chinese_converter', ['chineseConverter.title', 'chineseConverter.hint']],
  ['epub_beautify', ['epubBeautify.title', 'epubBeautify.hint']],
  ['epub_fixer', ['epubFixer.title', 'epubFixer.hint']],
  ['epub_merge', ['epubMerge.title', 'epubMerge.description']],
  ['epub_split', ['epubSplit.title', 'epubSplit.hint']],
  ['formats_pruning', ['formatsPruning.title', 'formatsPruning.description']],
  ['merge_formats_tool', ['mergeFormats.title', 'mergeFormats.hint']],
  ['mimo_tts', ['mimoTts.title', 'mimoTts.hint']],
  ['rare_book_downloader', ['rareBookDownloader.title', 'rareBookDownloader.subtitle']],
  ['review_book_language', ['reviewBookLanguage.title', 'reviewBookLanguage.description']],
  ['text_processor', ['textProcessor.title', 'textProcessor.description']],
  ['text_replace', ['textReplace.title', 'textReplace.hint']],
  ['txt_encoding_fixer', ['txtEncodingFixer.title', 'txtEncodingFixer.hint']],
]);

export default {
  data: () => ({
    tools: [],
    loading: false,
    error: null,
    devMode: false,
    storeTools: [],
    storeLoading: false,
    busyToolId: null,
    installDialog: false,
    installFile: null,
    installing: false,
    updateDialog: false,
    updateTarget: null,
    updateFile: null,
    updating: false,
    uninstallDialog: false,
    uninstallTarget: null,
    restartDialog: false,
    restarting: false,
    errorDialog: false,
    errorTarget: null,
    pinnedIds: [],
    toolSearchOpen: false,
    toolKeyword: "",
    storeSearchOpen: false,
    storeKeyword: "",
  }),
  computed: {
    // 有声书模块关掉时，Mimo-TTS 这个「生成有声书」的工具也一并收起
    audioModuleOn() {
      const mods =
        (this.$store.state.sys && this.$store.state.sys.modules) || {};
      return mods.audio !== false;
    },
    visibleTools() {
      const tools = this.audioModuleOn ? this.tools : this.tools.filter((t) => t.id !== 'mimo_tts');
      return tools.map((tool) => {
        const labels = BUILTIN_LABELS.get(tool.id);
        if (!labels || tool.type !== 'builtin' || tool.source !== 'bundled') return tool;
        const [title, description] = labels;
        return { ...tool, name: this.$t(title), description: this.$t(description) };
      });
    },
    sortedTools() {
      const pinnedSet = new Set(this.pinnedIds);
      const pinnedTools = this.pinnedIds
        .map((id) => this.visibleTools.find((t) => t.id === id))
        .filter(Boolean);
      const restTools = this.visibleTools.filter((t) => !pinnedSet.has(t.id));
      return [...pinnedTools, ...restTools];
    },
    filteredTools() {
      const kw = this.toolKeyword.trim().toLowerCase();
      if (!kw) return this.sortedTools;
      return this.sortedTools.filter(
        (t) =>
          `${t.name || ""} ${t.description || ""}`.toLowerCase().includes(kw),
      );
    },
    filteredStoreTools() {
      const kw = this.storeKeyword.trim().toLowerCase();
      if (!kw) return this.storeTools;
      return this.storeTools.filter(
        (e) =>
          `${e.name || ""} ${e.description || ""}`
            .toLowerCase()
            .includes(kw),
      );
    },
  },
  created() {
    useHead(() => {
      return { title: this.$t("toolbox.pageTitle") };
    });
    this.$store.commit("navbar", true);
  },
  mounted() {
    this.loadPinned();
    // 页面先渲染出来，工具列表和商店索引各自异步加载、互不阻塞，
    // 避免像之前 asyncData 那样等两个接口都返回才能进入页面。
    this.fetchList();
    this.fetchStore();
  },
  methods: {
    toggleToolSearch() {
      this.toolSearchOpen = !this.toolSearchOpen;
      if (!this.toolSearchOpen) this.toolKeyword = "";
    },
    toggleStoreSearch() {
      this.storeSearchOpen = !this.storeSearchOpen;
      if (!this.storeSearchOpen) this.storeKeyword = "";
    },
    isPinned(tool) {
      return this.pinnedIds.includes(tool.id);
    },
    loadPinned() {
      try {
        const raw = localStorage.getItem(PINNED_TOOLS_KEY);
        this.pinnedIds = raw ? JSON.parse(raw) : [];
      } catch (e) {
        this.pinnedIds = [];
      }
    },
    savePinned() {
      try {
        localStorage.setItem(PINNED_TOOLS_KEY, JSON.stringify(this.pinnedIds));
      } catch (e) {
        // localStorage unavailable (private mode, quota, ...): pin order just won't persist.
      }
    },
    // 工具列表会变化（安装/卸载/商店更新），已 pin 但已不在当前列表中的 id 需要清除。
    cleanPinned() {
      const validIds = new Set(this.tools.map((t) => t.id));
      const filtered = this.pinnedIds.filter((id) => validIds.has(id));
      if (filtered.length !== this.pinnedIds.length) {
        this.pinnedIds = filtered;
        this.savePinned();
      }
    },
    togglePin(tool) {
      const idx = this.pinnedIds.indexOf(tool.id);
      if (idx >= 0) {
        this.pinnedIds.splice(idx, 1);
      } else {
        this.pinnedIds.unshift(tool.id);
      }
      this.savePinned();
    },
    openErrorDialog(tool) {
      this.errorTarget = tool;
      this.errorDialog = true;
    },
    goToTool(tool) {
      if (tool.status === "error") return;
      const toolPage = tool.page || tool.id;
      // 统一走 /toolbox/{page}：内置工具（source==='bundled'）有自己构建期就存在的静态页面，
      // Nuxt 按"静态路由优先于动态路由"自动匹配到它；没有静态页面的工具（外部工具，或被
      // "更新"覆盖过的内置工具）会落到通用承载页 /toolbox/_id.vue，用 <iframe> 加载，
      // 见 document/Toolbox_Dynamic_Design.md 4.3 节。
      this.$router.push(`/toolbox/${toolPage}`);
    },
    // 刷新按钮 / 安装卸载后的重新加载：两块各自独立请求、独立控制自己的 loading，
    // 但仍返回一个 Promise，方便调用方在需要时 await（比如装完再弹重启提示）。
    fetchAll() {
      return Promise.all([this.fetchList(), this.fetchStore()]);
    },
    async fetchList() {
      this.loading = true;
      this.error = null;
      try {
        const listRsp = await this.$backend("/toolbox/list?include_disabled=1");
        if (listRsp.err !== "ok") {
          this.error = listRsp.msg || listRsp.err;
          return;
        }
        this.tools = listRsp.tools || [];
        this.devMode = !!listRsp.dev_mode;
        this.cleanPinned();
      } catch (e) {
        this.error = String(e);
      } finally {
        this.loading = false;
      }
    },
    async fetchStore(refresh = false) {
      this.storeLoading = true;
      try {
        const storeRsp = await this.$backend(
          refresh ? "/toolbox/store/index?refresh=1" : "/toolbox/store/index",
        );
        this.storeTools =
          (storeRsp && storeRsp.err === "ok" && storeRsp.tools) || [];
      } catch (e) {
        // 商店索引是锦上添花的区块，加载失败不影响上面的工具列表，静默忽略即可。
      } finally {
        this.storeLoading = false;
      }
    },
    async toggleEnabled(tool) {
      this.busyToolId = tool.id;
      const action = tool.status === "enabled" ? "disable" : "enable";
      try {
        const rsp = await this.$backend(`/toolbox/${tool.id}/${action}`, {
          method: "POST",
        });
        if (rsp.err !== "ok") {
          this.$alert("error", rsp.msg || rsp.err);
          return;
        }
        this.$alert('success', this.$t(action === 'enable' ? 'toolbox.status.enabled' : 'toolbox.status.disabled'));
        await this.fetchAll();
      } catch (e) {
        this.$alert("error", String(e));
      } finally {
        this.busyToolId = null;
      }
    },
    confirmUninstall(tool) {
      this.uninstallTarget = tool;
      this.uninstallDialog = true;
    },
    async doUninstall() {
      const tool = this.uninstallTarget;
      this.uninstallDialog = false;
      if (!tool) return;
      this.busyToolId = tool.id;
      try {
        const rsp = await this.$backend(`/toolbox/${tool.id}`, {
          method: "DELETE",
        });
        if (rsp.err !== "ok") {
          this.$alert("error", rsp.msg || rsp.err);
          return;
        }
        this.$alert('success', this.$t('toolbox.uninstalled'));
        await this.fetchAll();
      } catch (e) {
        this.$alert("error", String(e));
      } finally {
        this.busyToolId = null;
      }
    },
    async submitInstall() {
      if (!this.installFile) return;
      this.installing = true;
      try {
        const formData = new FormData();
        formData.append("file", this.installFile);
        const response = await fetch("/api/toolbox/install/upload", {
          method: "POST",
          body: formData,
        });
        const rsp = await response.json();
        if (rsp.err !== "ok") {
          this.$alert("error", rsp.msg || rsp.err);
          return;
        }
        this.installDialog = false;
        this.installFile = null;
        await this.fetchAll();
        this.restartDialog = true;
      } catch (e) {
        this.$alert("error", String(e));
      } finally {
        this.installing = false;
      }
    },
    openUpdateDialog(tool) {
      this.updateTarget = tool;
      this.updateFile = null;
      this.updateDialog = true;
    },
    async submitUpdate() {
      if (!this.updateFile || !this.updateTarget) return;
      this.updating = true;
      try {
        const formData = new FormData();
        formData.append("file", this.updateFile);
        const response = await fetch(
          `/api/toolbox/${this.updateTarget.id}/update/upload`,
          { method: "POST", body: formData },
        );
        const rsp = await response.json();
        if (rsp.err !== "ok") {
          this.$alert("error", rsp.msg || rsp.err);
          return;
        }
        this.updateDialog = false;
        this.updateFile = null;
        await this.fetchAll();
        this.restartDialog = true;
      } catch (e) {
        this.$alert("error", String(e));
      } finally {
        this.updating = false;
      }
    },
    async installFromStore(entry) {
      this.busyToolId = entry.tool_id;
      try {
        const rsp = await this.$backend(`/toolbox/${entry.tool_id}/install`, {
          method: "POST",
        });
        if (rsp.err !== "ok") {
          this.$alert("error", rsp.msg || rsp.err);
          return;
        }
        await this.fetchAll();
        this.restartDialog = true;
      } catch (e) {
        this.$alert("error", String(e));
      } finally {
        this.busyToolId = null;
      }
    },
    async doRestartServer() {
      this.restarting = true;
      try {
        const rsp = await this.$backend("/admin/restart", { method: "POST" });
        if (rsp.err !== "ok") {
          this.$alert("error", rsp.msg || rsp.err);
          return;
        }
        this.$alert('success', this.$t('settings.restart_success'));
        this.restartDialog = false;
      } catch (e) {
        this.$alert("error", String(e));
      } finally {
        this.restarting = false;
      }
    },
  },
};
</script>

<style scoped>
.tool-card {
  position: relative;
  height: 100%;
  cursor: pointer;
  border-color: color-mix(
    in srgb,
    var(--at-color-primary) 45%,
    transparent
  ) !important;
  transition:
    box-shadow 0.2s,
    transform 0.2s;
}
.tool-card--error {
  cursor: default;
  border-color: color-mix(
    in srgb,
    var(--at-color-danger) 45%,
    transparent
  ) !important;
}
.toolbox-page .v-card.tool-card:hover {
  box-shadow: 0 6px 20px rgba(144, 202, 249, 0.45) !important;
  transform: translateY(-2px);
}
.tool-chips {
  gap: 4px;
}
.tool-disabled-chip {
  background-color: var(--at-bg-subtle-strong);
  color: var(--at-text-secondary);
}
.store-card {
  position: relative;
  transition:
    box-shadow 0.2s,
    transform 0.2s;
}
.toolbox-page .v-card.store-card:hover {
  box-shadow: 0 6px 20px rgba(224, 49, 49, 0.45) !important;
  transform: translateY(-2px);
}
/* 商店卡片右上角的精选星标 */
.store-favorite-badge {
  position: absolute;
  top: 6px;
  right: 6px;
}
/* 工具卡片右上角的置顶按钮 */
.pin-badge {
  position: absolute;
  top: 2px;
  right: 2px;
  z-index: 1;
}
.store-subtitle :deep(a) {
  text-decoration: underline;
}
.v-theme--dark .store-subtitle :deep(a) {
  color: yellow;
}
.tool-error-detail {
  white-space: pre-wrap;
  word-break: break-word;
  font-family: monospace;
  font-size: 13px;
  max-height: 50vh;
  overflow-y: auto;
}
.tool-search-field {
  max-width: 260px;
}
/* 简介固定为 3 行高度：文字不足时占位保持一致，超出时省略号截断 */
.tool-desc {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
  min-height: calc(1.5em * 3);
  line-height: 1.5em;
}
</style>
