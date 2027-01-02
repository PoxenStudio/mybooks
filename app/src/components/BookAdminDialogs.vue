<template>
  <div>
    <AppDialog
      v-model="dialog_set_cover"
      type="action"
      :title="$t('book.setCover')"
      icon="mdi-image-outline"
      max-width="400"
      :confirm-text="$t('common.ok')"
      @confirm="uploadCover"
    >
      <v-file-input
        v-model="cover_file"
        :label="$t('book.selectCover')"
        variant="outlined"
        density="compact"
        show-size
        accept="image/png,image/jpeg,image/webp"
        prepend-inner-icon="mdi-file-image"
        :error-messages="cover_error"
      ></v-file-input>
    </AppDialog>

    <!-- 删除书籍确认对话框 -->
    <AppDialog
      v-model="dialog_delete_book"
      type="confirm"
      :title="$t('book.deleteBook')"
      color="deep-orange"
      confirm-dark
      max-width="500"
      transition="dialog-bottom-transition"
      :confirm-text="$t('book.confirmDeleteBook')"
      :confirm-loading="deleting_book"
      @confirm="confirmDeleteBook"
    >
      <p>{{ $t("book.deleteBookConfirm") }}</p>
    </AppDialog>

    <!-- 重置书籍信息对话框 -->
    <AppDialog
      v-model="dialog_reset_info"
      type="action"
      :title="$t('book.resetInfo')"
      icon="mdi-refresh"
      max-width="460"
      :confirm-text="$t('common.ok')"
      :confirm-loading="resetting_info"
      :confirm-disabled="!hasResetSelection"
      @confirm="resetRefer"
    >
      <v-checkbox
        v-model="reset_meta"
        :label="$t('book.resetMeta')"
        hide-details
        density="compact"
      ></v-checkbox>
      <v-checkbox
        v-model="reset_comments"
        :label="$t('book.resetComments')"
        hide-details
        density="compact"
      ></v-checkbox>
      <v-checkbox
        v-model="reset_cover"
        :label="$t('book.resetCover')"
        hide-details
        density="compact"
      ></v-checkbox>
      <p v-if="!hasResetSelection" class="text-error text-caption mt-2 mb-0">
        {{ $t("book.resetSelectAtLeastOne") }}
      </p>
    </AppDialog>

    <!-- 读书分享卡片对话框 -->
    <AppDialog
      v-model="dialog_share_card"
      :persistent="false"
      type="action"
      :title="$t('book.generateShareCard')"
      icon="mdi-card-bulleted-outline"
      max-width="640"
      :dismiss-label="$t('common.close')"
      :confirm-text="$t('book.downloadShareCard')"
      confirm-icon="mdi-download"
      :hide-footer-button="!share_card_image_url || share_card_generating"
      @confirm="downloadShareCard"
    >
      <ShareCardView
        :image-url="share_card_image_url"
        :generating="share_card_generating"
        :alt="book.title"
      />
    </AppDialog>

    <!-- 图章位置选择对话框 -->
    <AppDialog
      v-model="dialog_stamp_position"
      type="action"
      :title="$t('book.selectStampPosition')"
      icon="mdi-postage-stamp"
      max-width="500"
      :confirm-text="$t('common.ok')"
      :confirm-disabled="!stamp_selected_position"
      @confirm="confirmAddStamp"
    >
      <p class="mb-4">{{ $t("book.selectStampPositionDesc") }}</p>
      <v-row justify="center">
        <v-col cols="auto">
          <div
            style="
              display: inline-grid;
              grid-template-columns: repeat(3, 60px);
              grid-gap: 8px;
            "
          >
            <v-btn
              v-for="pos in stampPositions"
              :key="pos.value"
              :color="stamp_selected_position === pos.value ? 'primary' : ''"
              @click="stamp_selected_position = pos.value"
              size="small"
              variant="outlined"
              style="min-width: 60px; height: 60px"
            >
              <v-icon size="small">{{ pos.icon }}</v-icon>
            </v-btn>
          </div>
        </v-col>
      </v-row>
    </AppDialog>
  </div>
</template>

<script>
import ShareCardView from "~/components/ShareCardView.vue";
import {
  downloadImage,
  renderBookShareCard,
  shareCardFileName,
} from "~/utils/bookShareCard";
import { siteBaseUrl } from "~/utils/siteUrl";

export default {
  components: {
    ShareCardView,
  },
  props: {
    book: {
      type: Object,
      required: true,
    },
    stampEnabled: {
      type: Boolean,
      default: false,
    },
    stampDefaultPosition: {
      type: String,
      default: "bottom-right",
    },
  },
  data() {
    return {
      dialog_set_cover: false,
      cover_file: null,
      cover_error: "",
      dialog_delete_book: false,
      deleting_book: false,
      dialog_reset_info: false,
      reset_meta: true,
      reset_comments: true,
      reset_cover: true,
      resetting_info: false,
      dialog_share_card: false,
      share_card_generating: false,
      share_card_image_url: null,
      dialog_stamp_position: false,
      stamp_selected_position: "",
      stampPositions: [
        { value: "top-left", icon: "mdi-format-align-top" },
        { value: "top-center", icon: "mdi-format-align-top" },
        { value: "top-right", icon: "mdi-format-align-top" },
        { value: "center-left", icon: "mdi-format-align-middle" },
        { value: "center", icon: "mdi-format-align-middle" },
        { value: "center-right", icon: "mdi-format-align-middle" },
        { value: "bottom-left", icon: "mdi-format-align-bottom" },
        { value: "bottom-center", icon: "mdi-format-align-bottom" },
        { value: "bottom-right", icon: "mdi-format-align-bottom" },
      ],
    };
  },
  computed: {
    hasResetSelection() {
      return this.reset_meta || this.reset_comments || this.reset_cover;
    },
    hasEpubAzw3OrPDF() {
      if (!this.book || !this.book.files) return false;
      return this.book.files.some((file) => {
        const format = file.format.toLowerCase();
        return format === "epub" || format === "azw3" || format === "pdf";
      });
    },
  },
  methods: {
    openSetCover() {
      this.cover_error = "";
      this.dialog_set_cover = true;
    },
    uploadCover() {
      this.cover_error = "";
      if (!this.cover_file) {
        this.cover_error = this.$t("book.noCoverSelected");
        return;
      }
      const file = this.cover_file;
      if (file.size > 3 * 1024 * 1024) {
        this.cover_error = this.$t("book.coverTooLarge");
        return;
      }
      const type = file.type;
      if (
        type !== "image/jpeg" &&
        type !== "image/png" &&
        type !== "image/webp"
      ) {
        this.cover_error = this.$t("book.coverTypeInvalid");
        return;
      }
      const form = new FormData();
      form.append("cover_data", file);
      this.$backend(`/book/${this.book.id}/cover`, {
        method: "POST",
        body: form,
      }).then((resp) => {
        if (resp.err === "ok") {
          this.dialog_set_cover = false;
          location.reload();
        } else {
          this.cover_error = resp.msg || this.$t("book.coverUploadFailed");
        }
      });
    },
    openReset() {
      this.reset_meta = true;
      this.reset_comments = true;
      this.reset_cover = true;
      this.dialog_reset_info = true;
    },
    resetRefer() {
      if (!this.hasResetSelection) return;
      this.resetting_info = true;
      this.$backend("/book/" + this.book.id + "/refer", {
        method: "POST",
        body: new URLSearchParams({
          reset: "yes",
          reset_meta: this.reset_meta ? "yes" : "no",
          reset_comments: this.reset_comments ? "yes" : "no",
          reset_cover: this.reset_cover ? "yes" : "no",
        }),
      })
        .then((rsp) => {
          if (rsp.err === "ok") {
            this.dialog_reset_info = false;
            this.$alert("success", this.$t("book.resetSuccessful"));
            this.$router.push("/book/" + this.book.id);
            location.reload();
          } else {
            this.$alert("error", rsp.msg);
          }
        })
        .finally(() => {
          this.resetting_info = false;
        });
    },
    openDeleteBook() {
      this.dialog_delete_book = true;
    },
    confirmDeleteBook() {
      if (this.deleting_book) {
        return;
      }
      this.deleting_book = true;
      this.$backend("/book/" + this.book.id + "/delete", {
        method: "POST",
      })
        .then((rsp) => {
          this.dialog_delete_book = false;
          if (rsp.err === "ok") {
            this.$alert("success", this.$t("message.deleteSuccess"));
            this.$router.push("/");
          } else {
            this.$alert("error", rsp.msg);
          }
        })
        .finally(() => {
          this.deleting_book = false;
        });
    },
    addStampToCover() {
      if (!this.hasEpubAzw3OrPDF) {
        this.$alert("error", this.$t("book.needEpubOrAzw3"));
        return;
      }
      this.stamp_selected_position = this.stampDefaultPosition;
      this.dialog_stamp_position = true;
    },
    confirmAddStamp() {
      if (!this.stamp_selected_position) {
        return;
      }

      this.dialog_stamp_position = false;

      this.$backend("/book/" + this.book.id + "/addstamp", {
        method: "POST",
        body: JSON.stringify({ position: this.stamp_selected_position }),
      })
        .then((rsp) => {
          if (rsp.err === "ok") {
            this.$alert("success", rsp.msg || this.$t("book.addStampSuccess"));
          } else {
            this.$alert("error", rsp.msg || this.$t("book.addStampFailed"));
          }
        })
        .catch((_err) => {
          this.$alert("error", this.$t("book.addStampFailed"));
        });
    },
    async generateShareCard() {
      this.share_card_image_url = null;
      this.share_card_generating = true;
      this.dialog_share_card = true;

      try {
        this.share_card_image_url = await renderBookShareCard({
          title: this.book.title,
          comments: this.book.comments,
          coverUrl: this.book.img,
          qrUrl: `${siteBaseUrl(this.$store)}/read/${this.book.id}`,
          siteTitle: localStorage.getItem("sys_title") || "MyBooks",
        });
      } catch (err) {
        console.error("生成读书卡片失败:", err);
        this.$alert("error", this.$t("book.shareCardFailed"));
        this.dialog_share_card = false;
      } finally {
        this.share_card_generating = false;
      }
    },
    downloadShareCard() {
      if (!this.share_card_image_url) return;
      downloadImage(
        this.share_card_image_url,
        `${shareCardFileName(this.book.title)}.png`,
      );
    },
  },
};
</script>
