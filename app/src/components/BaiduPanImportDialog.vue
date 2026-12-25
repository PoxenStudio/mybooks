<template>
  <AppDialog
    v-model="show"
    type="action"
    :title="$t('imports.baidu_pan_dialog_title')"
    color="blue-darken-4"
    confirm-dark
    max-width="640"
    :confirm-text="confirmText"
    :confirm-loading="checking || starting"
    :confirm-disabled="confirmDisabled"
    :dismiss-disabled="starting"
    @confirm="onConfirm"
  >
    <v-btn-toggle
      v-model="mode"
      mandatory
      density="compact"
      class="mb-3"
      @update:model-value="onModeChange"
    >
      <v-btn value="netdisk">
        <v-icon start size="small">mdi-folder</v-icon
        >{{ $t("imports.baidu_pan_mode_netdisk") }}
      </v-btn>
      <v-btn value="share" :disabled="!shareReady">
        <v-icon start size="small">mdi-link-variant</v-icon
        >{{ $t("imports.baidu_pan_mode_share") }}
      </v-btn>
    </v-btn-toggle>
    <v-alert
      v-if="!status.authorized"
      type="info"
      density="compact"
      variant="tonal"
      class="mb-2"
    >
      {{ $t("imports.baidu_pan_need_auth") }}
    </v-alert>

    <template v-if="mode === 'netdisk'">
      <div class="d-flex align-center flex-wrap mb-2">
        <v-chip
          size="small"
          :color="dir ? 'blue-darken-4' : 'amber-darken-3'"
          :class="dir ? 'text-white' : 'text-black'"
          class="mr-1"
          @click="openDir('')"
        >
          <v-icon size="small">mdi-home</v-icon>
        </v-chip>
        <template v-for="(b, i) in browse.breadcrumb" :key="b.path">
          <v-icon size="small">mdi-chevron-right</v-icon>
          <v-chip
            size="small"
            :color="
              i === browse.breadcrumb.length - 1
                ? 'amber-darken-3'
                : 'blue-darken-4'
            "
            :class="
              i === browse.breadcrumb.length - 1 ? 'text-black' : 'text-white'
            "
            class="mx-1"
            @click="openDir(b.path)"
            >{{ b.name }}</v-chip
          >
        </template>
      </div>
      <v-list density="compact" class="py-0 baidu-pan-file-list">
        <v-list-item class="baidu-pan-file-head">
          <template #prepend>
            <v-checkbox
              :model-value="allChecked"
              :indeterminate="someChecked && !allChecked"
              :disabled="!ebooks.length"
              hide-details
              class="mt-0 pt-0"
              @update:model-value="toggleAll"
            ></v-checkbox>
          </template>
          <div class="d-flex align-center">
            <span class="text-caption font-weight-medium">{{
              $t("imports.baidu_pan_name")
            }}</span>
            <v-spacer></v-spacer>
            <span class="text-caption font-weight-medium">{{
              $t("imports.baidu_pan_size")
            }}</span>
          </div>
        </v-list-item>
        <v-divider></v-divider>
        <div class="baidu-pan-file-body">
          <v-progress-linear
            v-if="loading"
            indeterminate
            height="2"
          ></v-progress-linear>
          <v-list-item
            v-if="dir && dir !== rootDir"
            @click="openDir(parentDir)"
          >
            <template #prepend
              ><v-icon color="amber-darken-3"
                >mdi-folder-arrow-up</v-icon
              ></template
            >
            <v-list-item-title>..</v-list-item-title>
          </v-list-item>
          <v-list-item
            v-for="d in browse.dirs"
            :key="d.path"
            @click="openDir(d.path)"
          >
            <template #prepend
              ><v-icon color="amber-darken-3">mdi-folder</v-icon></template
            >
            <v-list-item-title class="text-body-2">{{
              d.name
            }}</v-list-item-title>
          </v-list-item>
          <v-list-item v-for="f in ebooks" :key="f.path" @click="toggleOne(f)">
            <template #prepend>
              <v-checkbox
                :model-value="isSelected(f)"
                hide-details
                class="mt-0 pt-0"
                @click.stop
                @update:model-value="toggleOne(f)"
              ></v-checkbox>
            </template>
            <div class="d-flex align-center">
              <span class="text-body-2 text-truncate">{{ f.name }}</span>
              <v-spacer></v-spacer>
              <span
                class="text-medium-emphasis text-caption ml-2 flex-shrink-0"
                >{{ bytesText(f.size) }}</span
              >
            </div>
          </v-list-item>
          <div
            v-if="!loading && !browse.dirs.length && !ebooks.length"
            class="text-center text-medium-emphasis py-6"
          >
            {{ $t("imports.baidu_pan_empty") }}
          </div>
        </div>
      </v-list>
      <div class="text-caption text-medium-emphasis mt-1">
        {{ $t("imports.baidu_pan_selected", { count: selected.length }) }}
      </div>
      <v-checkbox
        v-model="form.recursive"
        :label="$t('imports.baidu_pan_recursive')"
        :disabled="selected.length > 0"
        hide-details
        class="mt-2"
        @update:model-value="resetCheck"
      ></v-checkbox>
    </template>

    <template v-else>
      <v-text-field
        v-model="form.url"
        :label="$t('imports.baidu_pan_link')"
        variant="outlined"
        density="compact"
        hide-details
        name="baidu-pan-share-url"
        autocomplete="off"
        data-lpignore="true"
        data-1p-ignore
        @update:model-value="onShareInput"
        @blur="maybeBrowseShare"
        @keydown.enter="maybeBrowseShare"
      ></v-text-field>
      <v-text-field
        v-model="form.pwd"
        :label="$t('imports.baidu_pan_password')"
        type="password"
        variant="outlined"
        density="compact"
        hide-details
        class="mt-3"
        name="baidu-pan-share-password"
        autocomplete="new-password"
        data-lpignore="true"
        data-1p-ignore
        @update:model-value="onShareInput"
        @blur="maybeBrowseShare"
        @keydown.enter="maybeBrowseShare"
      ></v-text-field>
      <v-progress-linear
        v-if="share.loading && !share.browsed"
        indeterminate
        height="2"
        class="mt-3"
      ></v-progress-linear>

      <template v-if="share.browsed">
        <div class="d-flex align-center flex-wrap mb-2 mt-1">
          <v-chip
            size="small"
            :color="share.dir === '/' ? 'amber-darken-3' : 'blue-darken-4'"
            :class="share.dir === '/' ? 'text-black' : 'text-white'"
            class="mr-1"
            @click="openShareDir('/')"
          >
            <v-icon size="small">mdi-home</v-icon>
          </v-chip>
          <template v-for="(b, i) in share.breadcrumb.slice(1)" :key="b.path">
            <v-icon size="small">mdi-chevron-right</v-icon>
            <v-chip
              size="small"
              :color="
                i === share.breadcrumb.length - 2
                  ? 'amber-darken-3'
                  : 'blue-darken-4'
              "
              :class="
                i === share.breadcrumb.length - 2 ? 'text-black' : 'text-white'
              "
              class="mx-1"
              @click="openShareDir(b.path)"
              >{{ b.name }}</v-chip
            >
          </template>
        </div>
        <v-list density="compact" class="py-0 baidu-pan-file-list">
          <v-list-item class="baidu-pan-file-head">
            <template #prepend>
              <v-checkbox
                :model-value="shareAllChecked"
                :indeterminate="shareSomeChecked && !shareAllChecked"
                :disabled="!share.ebooks.length"
                hide-details
                class="mt-0 pt-0"
                @update:model-value="toggleShareAll"
              ></v-checkbox>
            </template>
            <div class="d-flex align-center">
              <span class="text-caption font-weight-medium">{{
                $t("imports.baidu_pan_name")
              }}</span>
              <v-spacer></v-spacer>
              <span class="text-caption font-weight-medium">{{
                $t("imports.baidu_pan_size")
              }}</span>
            </div>
          </v-list-item>
          <v-divider></v-divider>
          <div class="baidu-pan-file-body">
            <v-progress-linear
              v-if="share.loading"
              indeterminate
              height="2"
            ></v-progress-linear>
            <v-list-item
              v-if="share.breadcrumb.length > 1"
              @click="openShareDir(shareParentDir)"
            >
              <template #prepend
                ><v-icon color="amber-darken-3"
                  >mdi-folder-arrow-up</v-icon
                ></template
              >
              <v-list-item-title>..</v-list-item-title>
            </v-list-item>
            <v-list-item v-for="d in share.dirs" :key="d.path">
              <template #prepend>
                <v-checkbox
                  :model-value="isShareSelected(d)"
                  hide-details
                  class="mt-0 pt-0"
                  @click.stop
                  @update:model-value="toggleShareDir(d)"
                ></v-checkbox>
              </template>
              <div class="baidu-pan-dir-row" @click="openShareDir(d.path)">
                <div class="d-flex align-center">
                  <v-icon color="amber-darken-3" size="small" class="mr-1"
                    >mdi-folder</v-icon
                  >
                  <span class="text-body-2 text-truncate">{{ d.name }}</span>
                </div>
              </div>
            </v-list-item>
            <v-list-item
              v-for="f in shareEbooks"
              :key="f.path"
              @click="toggleShareFile(f)"
            >
              <template #prepend>
                <v-checkbox
                  :model-value="isShareSelected(f)"
                  hide-details
                  class="mt-0 pt-0"
                  @click.stop
                  @update:model-value="toggleShareFile(f)"
                ></v-checkbox>
              </template>
              <div class="d-flex align-center">
                <span class="text-body-2 text-truncate">{{ f.name }}</span>
                <v-spacer></v-spacer>
                <span
                  class="text-medium-emphasis text-caption ml-2 flex-shrink-0"
                  >{{ bytesText(f.size) }}</span
                >
              </div>
            </v-list-item>
            <div
              v-if="!share.loading && !share.dirs.length && !shareEbooks.length"
              class="text-center text-medium-emphasis py-6"
            >
              {{ $t("imports.baidu_pan_empty") }}
            </div>
            <div v-if="share.has_more" class="text-center py-2">
              <v-btn
                variant="text"
                color="blue-darken-4"
                :loading="share.loading"
                @click="loadMoreShare"
              >
                {{ $t("imports.baidu_pan_load_more") }}
              </v-btn>
            </div>
          </div>
        </v-list>
        <div
          v-if="shareSelected.length"
          class="text-caption text-medium-emphasis mt-1"
        >
          {{
            $t("imports.baidu_pan_share_selected", {
              files: shareFileCount,
              dirs: shareDirCount,
            })
          }}
        </div>
        <div class="text-caption text-medium-emphasis">
          {{ $t("imports.baidu_pan_share_all_hint") }}
        </div>
      </template>

      <v-checkbox
        v-model="form.recursive"
        :label="$t('imports.baidu_pan_recursive')"
        hide-details
        class="mt-2"
        @update:model-value="resetCheck"
      ></v-checkbox>

      <v-alert
        type="warning"
        density="compact"
        variant="tonal"
        class="mt-3 mb-0"
      >
        {{ $t("imports.baidu_pan_warning") }}
      </v-alert>
    </template>

    <v-alert
      v-if="error"
      type="error"
      density="compact"
      variant="tonal"
      class="mt-2 mb-0"
      >{{ error }}</v-alert
    >
    <v-alert
      v-if="sharePlan"
      type="info"
      density="compact"
      variant="tonal"
      class="mt-2 mb-0"
    >
      {{
        $t("imports.baidu_pan_check_result", {
          files: sharePlan.supported_files,
          size: bytesText(sharePlan.total_bytes),
          skipped: sharePlan.already_imported,
        })
      }}
      <span v-if="sharePlan.oversized_files > 0">
        {{
          $t("imports.baidu_pan_oversized", {
            count: sharePlan.oversized_files,
          })
        }}
      </span>
    </v-alert>
  </AppDialog>
</template>

<script>
export default {
  name: "BaiduPanImportDialog",
  props: {
    modelValue: { type: Boolean, default: false },
  },
  data() {
    return {
      mode: "netdisk",
      status: {},
      browse: { dirs: [], ebooks: [], breadcrumb: [] },
      rootDir: "",
      dir: "",
      loading: false,
      checking: false,
      starting: false,
      error: "",
      sharePlan: null,
      selected: [],
      shareSelected: [],
      share: {
        browsed: false,
        dir: "/",
        dirs: [],
        ebooks: [],
        breadcrumb: [],
        page: 1,
        has_more: false,
        loading: false,
      },
      form: { url: "", pwd: "", recursive: true },
    };
  },
  computed: {
    show: {
      get() {
        return this.modelValue;
      },
      set(val) {
        this.$emit("update:modelValue", val);
      },
    },
    shareReady() {
      const st = this.status || {};
      return !!(st.authorized && st.auto_transfer && st.cookie_configured);
    },
    confirmText() {
      if (this.mode === "netdisk") {
        return this.$t("imports.baidu_pan_confirm_import");
      }
      return this.sharePlan
        ? this.$t("imports.baidu_pan_start")
        : this.$t("imports.baidu_pan_check");
    },
    confirmDisabled() {
      if (this.checking || this.starting) return true;
      if (this.sharePlan) return false;
      if (this.mode === "share") return !this.form.url || !this.shareReady;
      return !this.status.authorized;
    },
    ebooks() {
      return this.browse.ebooks || [];
    },
    parentDir() {
      const parts = (this.dir || "").split("/").filter(Boolean);
      return "/" + parts.slice(0, -1).join("/");
    },
    allChecked() {
      return (
        this.ebooks.length > 0 && this.ebooks.every((f) => this.isSelected(f))
      );
    },
    someChecked() {
      return this.ebooks.some((f) => this.isSelected(f));
    },
    shareEbooks() {
      return this.share.ebooks || [];
    },
    shareParentDir() {
      const crumbs = this.share.breadcrumb || [];
      return crumbs.length > 1 ? crumbs[crumbs.length - 2].path : "/";
    },
    canBrowseShare() {
      return !!(this.form.url && this.shareReady);
    },
    shareAllChecked() {
      return (
        this.shareEbooks.length > 0 &&
        this.shareEbooks.every((f) => this.isShareSelected(f))
      );
    },
    shareSomeChecked() {
      return this.shareEbooks.some((f) => this.isShareSelected(f));
    },
    shareFileCount() {
      return this.shareSelected.filter((item) => !item.isdir).length;
    },
    shareDirCount() {
      return this.shareSelected.filter((item) => item.isdir).length;
    },
  },
  watch: {
    modelValue(val) {
      if (val) {
        this.resetDialog();
      }
    },
  },
  methods: {
    resetDialog() {
      this.mode = "netdisk";
      this.error = "";
      this.sharePlan = null;
      this.checking = false;
      this.starting = false;
      this.form = { url: "", pwd: "", recursive: true };
      this.browse = { dirs: [], ebooks: [], breadcrumb: [] };
      this.selected = [];
      this.shareSelected = [];
      this.share = this.blankShare();
      this.dir = "";
      this.loadStatus().then(() => {
        if (this.status.authorized) {
          this.openDir("");
        }
      });
    },
    loadStatus() {
      return this.$backend("/admin/baidu_pan/status")
        .then((rsp) => {
          if (rsp.err === "ok" && rsp.data) {
            this.status = rsp.data;
          }
          return this.status;
        })
        .catch(() => this.status);
    },
    openDir(path) {
      this.loading = true;
      this.resetCheck();
      return this.$backend(
        "/admin/baidu_pan/browse?dir=" +
          encodeURIComponent(path || "") +
          "&num=200",
      )
        .then((rsp) => {
          if (rsp.err !== "ok") {
            this.error = rsp.msg || rsp.err;
            return;
          }
          const data = rsp.data || {};
          this.browse = {
            dirs: data.dirs || [],
            ebooks: data.ebooks || [],
            breadcrumb: data.breadcrumb || [],
          };
          this.dir = data.dir || "";
          if (!this.rootDir) {
            this.rootDir = this.dir;
          }
        })
        .catch(() => {
          this.error = this.$t("imports.baidu_pan_check_failed");
        })
        .finally(() => {
          this.loading = false;
        });
    },
    onModeChange(mode) {
      if (mode === "share") {
        this.form.url = "";
        this.form.pwd = "";
        this.shareSelected = [];
        this.share = this.blankShare();
      }
      this.resetCheck();
    },
    blankShare() {
      return {
        browsed: false,
        dir: "/",
        dirs: [],
        ebooks: [],
        breadcrumb: [],
        page: 1,
        has_more: false,
        loading: false,
      };
    },
    onShareInput() {
      this.shareSelected = [];
      this.share = this.blankShare();
      this.resetCheck();
    },
    browseShare(path, page = 1) {
      if (!this.canBrowseShare) {
        return Promise.resolve(false);
      }
      const append = page > 1;
      this.share.loading = true;
      return this.$backend("/admin/baidu_pan/browse_share", {
        method: "POST",
        body: JSON.stringify({
          url: this.form.url.trim(),
          pwd: this.form.pwd,
          dir: path || "/",
          page,
          num: 200,
        }),
      })
        .then((rsp) => {
          if (rsp.err !== "ok") {
            if (rsp.err === "baidu_pan.password_required" && !this.form.pwd) {
              return false;
            }
            this.error = rsp.msg || rsp.err;
            return false;
          }
          const data = rsp.data || {};
          this.share = {
            browsed: true,
            dir: data.dir || "/",
            dirs: append
              ? this.share.dirs.concat(data.dirs || [])
              : data.dirs || [],
            ebooks: append
              ? this.share.ebooks.concat(data.ebooks || [])
              : data.ebooks || [],
            breadcrumb: data.breadcrumb || [],
            page: data.page || page,
            has_more: !!data.has_more,
            loading: false,
          };
          return true;
        })
        .catch(() => {
          this.error = this.$t("imports.baidu_pan_browse_failed");
          return false;
        })
        .finally(() => {
          this.share.loading = false;
        });
    },
    openShareDir(path) {
      this.resetCheck();
      return this.browseShare(path, 1);
    },
    maybeBrowseShare() {
      if (!this.canBrowseShare || this.share.loading || this.share.browsed) {
        return Promise.resolve(false);
      }
      return this.browseShare("/");
    },
    loadMoreShare() {
      return this.browseShare(this.share.dir, this.share.page + 1);
    },
    isShareSelected(item) {
      return this.shareSelected.some((sel) => sel.path === item.path);
    },
    toggleShareDir(dir) {
      const path = dir.path;
      this.shareSelected = this.isShareSelected(dir)
        ? this.shareSelected.filter((item) => item.path !== path)
        : [...this.shareSelected, { path, name: dir.name, isdir: true }];
      this.resetCheck();
    },
    toggleShareFile(file) {
      const path = file.path;
      this.shareSelected = this.isShareSelected(file)
        ? this.shareSelected.filter((item) => item.path !== path)
        : [
            ...this.shareSelected,
            {
              path,
              name: file.name,
              size: file.size,
              fs_id: file.fs_id,
              isdir: false,
            },
          ];
      this.resetCheck();
    },
    toggleShareAll(checked) {
      const current = this.shareEbooks.map((f) => f.path);
      const rest = this.shareSelected.filter(
        (item) => !current.includes(item.path),
      );
      const picked = this.shareEbooks.map((f) => ({
        path: f.path,
        name: f.name,
        size: f.size,
        fs_id: f.fs_id,
        isdir: false,
      }));
      this.shareSelected = checked ? [...rest, ...picked] : rest;
      this.resetCheck();
    },
    resetCheck() {
      this.sharePlan = null;
      this.error = "";
    },
    isSelected(file) {
      return this.selected.some((item) => item.path === file.path);
    },
    toggleOne(file) {
      this.selected = this.isSelected(file)
        ? this.selected.filter((item) => item.path !== file.path)
        : [...this.selected, file];
      this.resetCheck();
    },
    toggleAll(checked) {
      const current = this.ebooks.map((f) => f.path);
      const rest = this.selected.filter((item) => !current.includes(item.path));
      this.selected = checked ? [...rest, ...this.ebooks] : rest;
      this.resetCheck();
    },
    bytesText(bytes) {
      const value = Number(bytes || 0);
      if (!value) {
        return "0 B";
      }
      const units = ["B", "KB", "MB", "GB", "TB"];
      let index = 0;
      let size = value;
      while (size >= 1024 && index < units.length - 1) {
        size /= 1024;
        index += 1;
      }
      return `${size.toFixed(index === 0 ? 0 : 1)} ${units[index]}`;
    },
    body() {
      if (this.mode === "netdisk") {
        return {
          mode: "netdisk",
          dir: this.dir,
          recursive: this.form.recursive,
          files: this.selected.map((f) => ({
            path: f.path,
            name: f.name,
            fs_id: f.fs_id,
            size: f.size,
          })),
        };
      }
      return {
        mode: "share",
        url: this.form.url.trim(),
        pwd: this.form.pwd,
        recursive: this.form.recursive,
        files: this.shareSelected.map((item) => ({
          path: item.path,
          name: item.name,
          fs_id: item.fs_id || 0,
          size: item.size || 0,
          isdir: !!item.isdir,
        })),
      };
    },
    onConfirm() {
      if (this.mode === "netdisk" || this.sharePlan) {
        return this.run();
      }
      return this.check();
    },
    check() {
      if (this.checking) {
        return Promise.resolve(false);
      }
      if (this.mode === "share" && !this.form.url) {
        return Promise.resolve(false);
      }
      this.checking = true;
      this.error = "";
      return this.$backend("/admin/baidu_pan/check", {
        method: "POST",
        body: JSON.stringify(this.body()),
      })
        .then((rsp) => {
          if (rsp.err !== "ok") {
            this.sharePlan = null;
            this.error = rsp.msg || rsp.err;
            return false;
          }
          this.sharePlan = rsp.data;
          return true;
        })
        .catch(() => {
          this.sharePlan = null;
          this.error = this.$t("imports.baidu_pan_check_failed");
          return false;
        })
        .finally(() => {
          this.checking = false;
        });
    },
    run() {
      if (this.starting) {
        return Promise.resolve(false);
      }
      this.starting = true;
      this.error = "";
      return this.$backend("/admin/baidu_pan/run", {
        method: "POST",
        body: JSON.stringify(this.body()),
      })
        .then((rsp) => {
          if (rsp.err !== "ok" && rsp.err !== "baidu_pan.running") {
            this.error = rsp.msg || rsp.err;
            return false;
          }
          this.show = false;
          this.$emit("started");
          return true;
        })
        .catch(() => {
          this.error = this.$t("imports.baidu_pan_start_failed");
          return false;
        })
        .finally(() => {
          this.starting = false;
        });
    },
  },
};
</script>

<style scoped>
.baidu-pan-file-body {
  max-height: 360px;
  overflow-y: auto;
}

.baidu-pan-dir-row {
  cursor: pointer;
}
</style>
