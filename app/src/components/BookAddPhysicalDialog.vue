<template>
  <!-- 添加实体书对话框 -->
  <AppDialog
    v-if="$store.state.sys.allow.physical_books"
    v-model="isbn_dialog"
    type="action"
    :title="$t('upload.addPhysicalBook')"
    icon="mdi-book-plus"
    color="green"
    width="410"
    transition="dialog-bottom-transition"
    :dismiss-label="$t('upload.close')"
    :confirm-text="$t('upload.confirmAdd')"
    confirm-color="green"
    confirm-dark
    :confirm-loading="adding_book"
    :confirm-disabled="!isValidIsbn"
    @dismiss="cancelAddBook"
    @confirm="confirmAddBook"
  >
    <p class="text-body-1">{{ $t("upload.addPhysicalBookDesc") }}</p>
    <v-text-field
      ref="isbnField"
      v-model="isbn"
      :label="$t('upload.isbnLabel')"
      :placeholder="$t('upload.isbnPlaceholder')"
      variant="outlined"
      :rules="isbnRules"
      counter
      maxlength="17"
      :hint="$t('upload.isbnHint')"
      persistent-hint
      autofocus
      @keyup.enter="confirmAddBook"
      @update:model-value="clearValidationErrors"
    >
      <template v-slot:prepend-inner>
        <v-icon>mdi-barcode</v-icon>
      </template>
      <template v-slot:append-inner>
        <v-tooltip location="bottom">
          <template v-slot:activator="{ props }">
            <v-btn
              icon
              size="small"
              @click="triggerImageUpload"
              :loading="recognizing_barcode"
              :disabled="recognizing_barcode"
              color="primary"
              v-bind="props"
              variant="text"
            >
              <v-icon>mdi-camera</v-icon>
            </v-btn>
          </template>
          <span>{{ $t("upload.selectImageForBarcode") }}</span>
        </v-tooltip>
      </template>
    </v-text-field>

    <!-- 隐藏的文件输入框 -->
    <input
      ref="barcodeImageInput"
      type="file"
      accept="image/*"
      style="display: none"
      @change="handleImageUpload"
    />

    <!-- 继续添加checkbox -->
    <v-checkbox
      v-model="continueAdding"
      :label="$t('upload.continueAdding')"
      color="green"
      class="mt-4"
    ></v-checkbox>
  </AppDialog>
</template>

<script>
export default {
  data() {
    return {
      isbn_dialog: false,
      adding_book: false,
      isbn: "",
      continueAdding: false,
      recognizing_barcode: false,
      showValidationErrors: false,
    };
  },
  computed: {
    isValidIsbn: function () {
      if (!this.isbn) return false;
      const cleanIsbn = this.isbn.replace(/[-\s]/g, "");
      return (
        /^[0-9]{9}[0-9X]$/.test(cleanIsbn) || /^[0-9]{13}$/.test(cleanIsbn)
      );
    },
    isbnRules() {
      return [
        (v) => {
          if (!v && !this.showValidationErrors) {
            return true;
          }
          return !!v || this.$t("upload.isbnRequired");
        },
        (v) => {
          if (!v && !this.showValidationErrors) {
            return true;
          }
          return (v && v.length >= 10) || this.$t("upload.isbnMinLength");
        },
        (v) => {
          if (!v && !this.showValidationErrors) {
            return true;
          }
          return (
            (v && /^[0-9\-X]+$/.test(v)) || this.$t("upload.isbnInvalidFormat")
          );
        },
      ];
    },
  },
  mounted() {
    if (
      this.$route.query.continue_adding === "true" &&
      this.$store.state.sys.allow.physical_books
    ) {
      this.$nextTick(() => {
        this.isbn_dialog = true;
        this.continueAdding = true;
      });
    }
  },
  methods: {
    cancelAddBook() {
      this.isbn_dialog = false;
      this.isbn = "";
      this.continueAdding = false;
      this.showValidationErrors = false;
    },
    confirmAddBook() {
      this.showValidationErrors = true;

      this.$nextTick(() => {
        if (!this.isbn) {
          this.$alert("error", this.$t("upload.isbnRequired"));
          return;
        }

        if (!this.isValidIsbn) {
          this.$alert("error", this.$t("upload.invalidIsbn"));
          return;
        }

        this.adding_book = true;
        const cleanIsbn = this.isbn.replace(/[-\s]/g, "");

        this.$backend("/book/add", {
          method: "POST",
          body: JSON.stringify({
            isbn: cleanIsbn,
          }),
        })
          .then((rsp) => {
            this.isbn_dialog = false;
            if (rsp.err != "ok") {
              this.$alert("error", rsp.msg);
            } else {
              if (this.continueAdding) {
                this.$router.push(`/book/${rsp.book_id}?continue_adding=true`);
              } else {
                this.$alert("success", rsp.msg || this.$t("upload.bookAdded"));
                this.$router.push(`/book/${rsp.book_id}`);
              }
            }
          })
          .catch((error) => {
            this.$alert("error", "添加图书时发生错误: " + error.message);
          })
          .finally(() => {
            this.adding_book = false;
            this.isbn = "";
            if (!this.continueAdding) {
              this.continueAdding = false;
            }
          });
      });
    },
    clearValidationErrors() {
      if (this.isbn && this.showValidationErrors) {
        this.showValidationErrors = false;
      }
    },
    triggerImageUpload() {
      this.$refs.barcodeImageInput.click();
    },
    handleImageUpload(event) {
      const file = event.target.files[0];
      if (!file) return;

      if (!file.type.startsWith("image/")) {
        this.$alert("error", "请选择图片文件");
        return;
      }

      if (file.size > 10 * 1024 * 1024) {
        this.$alert("error", "图片文件不能超过10MB");
        return;
      }

      this.recognizing_barcode = true;

      const formData = new FormData();
      formData.append("barcode_image", file);

      this.$backend("/admin/barcode", {
        method: "POST",
        body: formData,
      })
        .then((response) => {
          if (response.err === "ok") {
            this.isbn = response.isbn;
            this.$nextTick(() => {
              this.$refs.isbnField && this.$refs.isbnField.validate();
            });
          } else if (response.err === "no_barcode") {
            this.$alert(
              "error",
              "未在图片中识别到条形码，请确保图片清晰且包含条形码",
            );
          } else if (response.err === "no_isbn") {
            this.$alert("warning", response.msg);
          } else {
            this.$alert("error", response.msg || "条形码识别失败");
          }
        })
        .catch((error) => {
          console.error("条形码识别错误:", error);
          this.$alert("error", "条形码识别服务出错，请稍后重试");
        })
        .finally(() => {
          this.recognizing_barcode = false;
          event.target.value = "";
        });
    },
  },
};
</script>
