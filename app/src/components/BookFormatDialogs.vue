<template>
  <div>
    <!-- 拆分格式对话框 -->
    <AppDialog
      v-model="dialog_separate"
      type="action"
      :title="$t('book.seperate')"
      icon="mdi-content-copy"
      max-width="500"
      :confirm-text="$t('common.ok')"
      :confirm-loading="separating_book"
      :confirm-disabled="!selectedSeparateFormat"
      @confirm="confirmSeparate"
    >
      <p class="mb-4">{{ $t("book.selectFormatToSeparate") }}</p>
      <v-radio-group v-model="selectedSeparateFormat">
        <v-radio
          v-for="file in book.files"
          :key="'sep-' + file.format"
          :value="file.format.toLowerCase()"
          :label="`${file.format} - ${formatFileSize(file.size)}`"
        ></v-radio>
      </v-radio-group>
      <v-alert type="info" density="compact" class="mt-4" variant="text">
        {{ $t("book.separateHint") }}
      </v-alert>
    </AppDialog>

    <!-- 格式转换对话框 -->
    <AppDialog
      v-model="dialog_convert"
      type="action"
      :title="$t('book.convert')"
      icon="mdi-swap-horizontal"
      max-width="500"
      :confirm-text="$t('book.startConvert')"
      :confirm-loading="convert_requesting"
      :confirm-disabled="!convertSource || !convertTarget"
      @confirm="confirmConvert"
    >
      <p class="mb-2 text-center">{{ $t("book.convertSourceFormat") }}</p>
      <div class="convert-format-row">
        <v-radio-group
          v-model="convertSource"
          class="convert-format-group"
          hide-details
          @update:model-value="onConvertSourceChange"
          inline
        >
          <v-radio
            v-for="fmt in convertSourceFormats"
            :key="'convert-source-' + fmt"
            :value="fmt"
            :label="fmt.toUpperCase()"
          ></v-radio>
        </v-radio-group>
      </div>
      <p class="mb-2 mt-4 text-center">{{ $t("book.convertTargetFormat") }}</p>
      <div class="convert-format-row">
        <v-radio-group
          v-model="convertTarget"
          class="convert-format-group"
          hide-details
          inline
        >
          <v-radio
            v-for="fmt in convertTargetFormats"
            :key="'convert-target-' + fmt"
            :value="fmt"
            :disabled="hasBookFormat(fmt)"
          >
            <template v-slot:label>
              {{ fmt.toUpperCase()
              }}<span
                v-if="hasBookFormat(fmt)"
                class="text-medium-emphasis ml-1"
                >{{ $t("book.convertFormatExists") }}</span
              >
            </template>
          </v-radio>
        </v-radio-group>
      </div>
    </AppDialog>

    <!-- 删除格式对话框 -->
    <AppDialog
      v-model="dialog_delete_format"
      type="action"
      :title="$t('book.deleteFormat')"
      icon="mdi-delete-outline"
      color="deep-orange"
      confirm-dark
      max-width="500"
      :confirm-text="$t('common.ok')"
      :confirm-loading="deleting_format"
      :confirm-disabled="!selectedDeletedFormat"
      @confirm="confirmDeleteFormat"
    >
      <p class="mb-4">{{ $t("book.selectFormatToDelete") }}</p>
      <v-radio-group v-model="selectedDeletedFormat">
        <v-radio
          v-for="file in book.files"
          :key="'del-' + file.format"
          :value="file.format.toLowerCase()"
          :label="`${file.format} - ${formatFileSize(file.size)}`"
        ></v-radio>
      </v-radio-group>
      <v-alert type="info" density="compact" class="mt-4" variant="text">
        {{ $t("book.deleteFormatHint") }}
      </v-alert>
    </AppDialog>

    <!-- 上传新格式对话框 -->
    <AppDialog
      v-model="dialog_upload_format"
      type="action"
      :title="$t('book.uploadNewFormat')"
      icon="mdi-file-upload-outline"
      max-width="500"
      :confirm-text="$t('book.upload')"
      :confirm-loading="uploading_format"
      :confirm-disabled="!upload_format_file"
      @confirm="confirmUploadFormat"
    >
      <p class="mb-4">{{ $t("book.uploadNewFormatDesc") }}</p>
      <v-file-input
        v-model="upload_format_file"
        :label="$t('book.selectFile')"
        variant="outlined"
        density="compact"
        show-size
        accept=".epub,.mobi,.azw,.azw3,.pdf,.txt,.fb2,.djvu,.uvz,.cbz"
        prepend-inner-icon="mdi-file-document"
      ></v-file-input>
      <v-checkbox
        v-model="upload_format_force"
        :label="$t('book.forceReplaceFormat')"
        density="compact"
        hide-details
        class="mt-0"
      ></v-checkbox>
      <v-alert type="info" density="compact" class="mt-4" variant="text">
        {{ $t("book.supportedFormatsUpload") }}
      </v-alert>
    </AppDialog>
  </div>
</template>

<script>
// 转换关系与 webserver/services/converter.py 的 CONVERT_RULES 保持一致
const CONVERT_RULES = {
  txt: ["epub", "azw3", "pdf"],
  epub: ["azw3", "pdf"],
  azw3: ["epub", "pdf"],
  mobi: ["epub", "pdf"],
  docx: ["azw3", "epub", "pdf"],
  fb2: ["azw3", "epub", "pdf"],
  pdf: ["epub"],
};
const CONVERT_SOURCE_PRIORITY = [
  "epub",
  "azw3",
  "mobi",
  "docx",
  "txt",
  "pdf",
  "fb2",
];
const CONVERT_OUTPUT_FORMATS = ["azw3", "epub", "pdf"];

export default {
  props: {
    book: {
      type: Object,
      required: true,
    },
  },
  emits: ["changed"],
  data() {
    return {
      dialog_separate: false,
      selectedSeparateFormat: null,
      separating_book: false,
      dialog_convert: false,
      convertSource: "",
      convertTarget: "",
      convert_requesting: false,
      dialog_delete_format: false,
      selectedDeletedFormat: null,
      deleting_format: false,
      dialog_upload_format: false,
      upload_format_file: null,
      upload_format_force: false,
      uploading_format: false,
    };
  },
  computed: {
    bookFormats() {
      if (!this.book || !this.book.files) {
        return [];
      }
      return this.book.files.map((file) => file.format.toLowerCase());
    },
    convertSourceFormats() {
      return CONVERT_SOURCE_PRIORITY.filter((fmt) =>
        this.bookFormats.includes(fmt),
      );
    },
    convertTargetFormats() {
      return CONVERT_RULES[this.convertSource] || [];
    },
  },
  methods: {
    formatFileSize(size) {
      if (size >= 1048576) {
        return parseInt(size / 1048576) + "MB";
      } else {
        return parseInt(size / 1024) + "KB";
      }
    },
    hasBookFormat(format) {
      return this.bookFormats.includes(format);
    },
    convertTargetsFor(source) {
      return (CONVERT_RULES[source] || []).filter(
        (fmt) => !this.hasBookFormat(fmt),
      );
    },
    openConvert() {
      const sources = this.convertSourceFormats;
      if (sources.length === 0) {
        this.$alert("error", this.$t("book.noConvertibleFormat"));
        return;
      }
      if (CONVERT_OUTPUT_FORMATS.every((fmt) => this.hasBookFormat(fmt))) {
        this.$alert("info", this.$t("book.convertNotNeeded"));
        return;
      }
      const convertible = sources
        .map((source) => ({ source, targets: this.convertTargetsFor(source) }))
        .find((item) => item.targets.length > 0);
      if (!convertible) {
        this.$alert("info", this.$t("book.convertNotNeeded"));
        return;
      }
      this.convertSource = convertible.source;
      this.convertTarget = convertible.targets[0];
      this.dialog_convert = true;
    },
    onConvertSourceChange() {
      const targets = this.convertTargetsFor(this.convertSource);
      this.convertTarget = targets.length > 0 ? targets[0] : "";
    },
    confirmConvert() {
      if (!this.convertSource || !this.convertTarget) {
        this.$alert("error", this.$t("book.selectConvertFormat"));
        return;
      }
      this.convert_requesting = true;
      this.$backend("/book/" + this.book.id + "/convert", {
        method: "POST",
        body: new URLSearchParams({
          source: this.convertSource,
          target: this.convertTarget,
        }),
      })
        .then((rsp) => {
          if (rsp.err === "ok") {
            this.dialog_convert = false;
            this.$alert(
              "success",
              rsp.content || rsp.msg || this.$t("book.convertSuccessful"),
            );
          } else {
            this.$alert("error", rsp.msg);
          }
        })
        .catch(() => {
          this.$alert("error", this.$t("book.convertFailed"));
        })
        .finally(() => {
          this.convert_requesting = false;
        });
    },
    openSeparate() {
      if (!this.book.files || this.book.files.length <= 1) {
        this.$alert("error", this.$t("book.needMultipleFormats"));
        return;
      }
      this.selectedSeparateFormat = this.book.files[0].format.toLowerCase();
      this.dialog_separate = true;
    },
    confirmSeparate() {
      if (!this.selectedSeparateFormat) {
        this.$alert("error", this.$t("book.selectFormat"));
        return;
      }

      this.separating_book = true;
      this.$backend("/book/" + this.book.id + "/separate", {
        method: "POST",
        body: JSON.stringify({ format: this.selectedSeparateFormat }),
      })
        .then((rsp) => {
          this.separating_book = false;
          if (rsp.err === "ok") {
            this.dialog_separate = false;
            this.$alert("success", rsp.msg || this.$t("book.separateSuccess"));
            if (rsp.new_book_id) {
              setTimeout(() => {
                this.$router.push("/book/" + rsp.new_book_id);
              }, 1500);
            } else {
              setTimeout(() => {
                location.reload();
              }, 1000);
            }
          } else {
            this.$alert("error", rsp.msg || this.$t("book.separateFailed"));
          }
        })
        .catch((_err) => {
          this.separating_book = false;
          this.$alert("error", this.$t("book.separateFailed"));
        });
    },
    openDeleteFormat() {
      if (!this.book.files || this.book.files.length <= 1) {
        this.$alert("error", this.$t("book.needMultipleFormats"));
        return;
      }
      this.selectedDeletedFormat = this.book.files[0].format.toLowerCase();
      this.dialog_delete_format = true;
    },
    confirmDeleteFormat() {
      if (!this.selectedDeletedFormat) {
        this.$alert("error", this.$t("book.selectFormat"));
        return;
      }

      this.deleting_format = true;
      this.$backend("/book/" + this.book.id + "/delete_format", {
        method: "POST",
        body: JSON.stringify({ format: this.selectedDeletedFormat }),
      })
        .then((rsp) => {
          this.deleting_format = false;
          if (rsp.err === "ok") {
            this.dialog_delete_format = false;
            this.$alert(
              "success",
              rsp.msg || this.$t("book.deleteFormatSuccess"),
            );
            this.$emit("changed");
          } else {
            this.$alert("error", rsp.msg || this.$t("book.deleteFormatFailed"));
          }
        })
        .catch((_err) => {
          this.deleting_format = false;
          this.$alert("error", this.$t("book.deleteFormatFailed"));
        });
    },
    openUploadFormat() {
      this.upload_format_file = null;
      this.upload_format_force = false;
      this.dialog_upload_format = true;
    },
    async confirmUploadFormat() {
      if (!this.upload_format_file) {
        this.$alert("error", this.$t("book.selectFileToUpload"));
        return;
      }

      this.uploading_format = true;
      try {
        const data = new FormData();
        data.append("ebook", this.upload_format_file);
        data.append("bid", this.book.id);
        if (this.upload_format_force) {
          data.append("force", "1");
        }

        const rsp = await this.$backend(
          "/book/upload?bid=" +
            this.book.id +
            (this.upload_format_force ? "&force=1" : ""),
          {
            method: "POST",
            body: data,
          },
        );

        this.uploading_format = false;

        if (rsp.err === "ok") {
          this.dialog_upload_format = false;
          this.$alert("success", rsp.msg || this.$t("book.uploadSuccess"));
          setTimeout(() => {
            location.reload();
          }, 1000);
        } else if (rsp.err === "format.already_exists") {
          this.$alert("error", rsp.msg || this.$t("book.formatAlreadyExists"));
        } else {
          this.$alert("error", rsp.msg || this.$t("book.uploadFailed"));
        }
      } catch (err) {
        this.uploading_format = false;
        console.error("Upload error:", err);
        this.$alert(
          "error",
          this.$t("book.uploadFailed") +
            ": " +
            (err.message || this.$t("book.uploadFailedNetwork")),
        );
      }
    },
  },
};
</script>

<style scoped>
.convert-format-row {
  text-align: center;
}
.convert-format-group {
  display: inline-block;
  width: auto;
  max-width: 100%;
  margin-top: 0;
  text-align: left;
}
.convert-format-group .v-radio {
  margin-right: 18px;
  margin-bottom: 4px;
}
.convert-format-group .v-radio:last-child {
  margin-right: 0;
}
.convert-format-group .v-selection-control__wrapper {
  margin-right: 4px;
}
</style>
