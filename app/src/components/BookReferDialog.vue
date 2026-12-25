<template>
  <v-card v-if="modelValue">
    <v-toolbar
      flat
      height="42"
      color="primary"
      class="app-dialog-toolbar refer-dialog-toolbar"
      theme="dark"
    >
      <v-toolbar-title>{{ $t("book.syncBookInfo") }}</v-toolbar-title>
      <v-spacer></v-spacer>
      <v-btn
        variant="text"
        :disabled="!!referSettingId"
        @click="close"
        >{{ $t("common.cancel") }}</v-btn
      >
    </v-toolbar>
    <v-card-text class="pt-4">
      <p class="py-6 text-center" v-if="refer_books_loading">
        <v-progress-circular
          indeterminate
          color="primary"
        ></v-progress-circular>
      </p>
      <p class="py-6 text-center" v-else-if="refer_books.length === 0">
        {{ $t("book.noMatchingInfo") }}
      </p>
      <template v-else>
        <p>{{ $t("book.selectMatchingRecord") }}</p>
        <book-cards :books="refer_books">
          <template #actions="{ book }">
            <v-card-actions>
              <v-chip
                class="mr-1 chip-ellipsis"
                size="small"
                v-if="book.author_sort"
                :title="book.author_sort"
              >
                {{ truncateText(book.author_sort, 14) }}
              </v-chip>
              <v-chip
                class="mr-1 chip-ellipsis"
                size="small"
                v-if="book.publisher"
                :title="book.publisher"
              >
                {{ truncateText(book.publisher, 14) }}
              </v-chip>
              <v-chip
                class="chip-ellipsis"
                size="small"
                v-if="book.pubyear"
                :title="String(book.pubyear)"
              >
                {{ truncateText(String(book.pubyear), 8) }}
              </v-chip>
            </v-card-actions>
            <v-divider></v-divider>
            <v-card-actions>
              <v-chip
                size="small"
                :href="book.website"
                target="__blank"
                :class="[
                  'text-white',
                  ['douban', 'amazon', 'douban_v2'].includes(book.provider_key)
                    ? 'provider-chip--green'
                    : 'provider-chip--nav',
                ]"
                >{{ book.source }}
              </v-chip>
              <v-spacer></v-spacer>
              <v-menu
                :disabled="book.title === 'BLOCKED' || !!referSettingId"
                location="bottom end"
              >
                <template v-slot:activator="{ props }">
                  <v-btn
                    color="primary"
                    size="small"
                    rounded
                    v-bind="props"
                    :disabled="
                      book.title === 'BLOCKED' ||
                      (!!referSettingId && referSettingId !== referBookId(book))
                    "
                    :loading="referSettingId === referBookId(book)"
                  >
                    <v-icon size="small">mdi-check</v-icon>
                    {{ $t("common.set") }}
                  </v-btn>
                </template>
                <v-list density="compact">
                  <v-list-item @click="setRefer(book)">
                    <v-list-item-title>{{
                      $t("book.setBookInfoAndImage")
                    }}</v-list-item-title>
                  </v-list-item>
                  <v-list-item @click="setRefer(book, { only_meta: 'yes' })">
                    <v-list-item-title>{{
                      $t("book.setBookInfoOnly")
                    }}</v-list-item-title>
                  </v-list-item>
                  <v-list-item @click="setRefer(book, { only_cover: 'yes' })">
                    <v-list-item-title>{{
                      $t("book.setBookImageOnly")
                    }}</v-list-item-title>
                  </v-list-item>
                  <v-list-item
                    @click="setRefer(book, { only_author_comments: 'yes' })"
                  >
                    <v-list-item-title>{{
                      $t("book.setAuthorAndCommentsOnly")
                    }}</v-list-item-title>
                  </v-list-item>
                </v-list>
              </v-menu>
            </v-card-actions>
          </template>
        </book-cards>
      </template>
    </v-card-text>
  </v-card>
</template>

<script>
import BookCards from "~/components/BookCards.vue";

export default {
  components: {
    BookCards,
  },
  props: {
    modelValue: {
      type: Boolean,
      default: false,
    },
    book: {
      type: Object,
      required: true,
    },
  },
  emits: ["update:modelValue"],
  data() {
    return {
      refer_books_loading: false,
      referSettingId: null,
      refer_books: [],
    };
  },
  watch: {
    modelValue(value) {
      if (value) this.load();
    },
  },
  methods: {
    close() {
      this.$emit("update:modelValue", false);
    },
    load() {
      this.refer_books_loading = true;
      const params = new URLSearchParams();
      if (this.book.title) params.append("title", this.book.title);
      if (this.book.isbn) params.append("isbn", this.book.isbn);
      if (this.book.publisher) params.append("publisher", this.book.publisher);
      const queryString = params.toString();
      const url = `/book/${this.book.id}/refer${queryString ? "?" + queryString : ""}`;

      this.$backend(url)
        .then((rsp) => {
          this.refer_books = rsp.books.map((b) => {
            b.href = "";
            b.img =
              b.cover_url && b.cover_url.startsWith("/")
                ? b.cover_url
                : "/get/pcover?url=" +
                  encodeURIComponent(b.cover_url) +
                  (b.website
                    ? "&website=" + encodeURIComponent(b.website)
                    : "");
            return b;
          });
        })
        .finally(() => {
          this.refer_books_loading = false;
        });
    },
    referBookId(book) {
      return `${book.provider_key}:${book.provider_value}`;
    },
    setRefer(book, opt) {
      if (this.referSettingId) return;
      const providerKey = book.provider_key;
      const providerValue = book.provider_value;
      this.referSettingId = this.referBookId(book);
      var data = new URLSearchParams(opt);
      data.append("provider_key", providerKey);
      data.append("provider_value", providerValue);
      data.append("metadata", JSON.stringify(book));
      this.$backend("/book/" + this.book.id + "/refer", {
        method: "POST",
        body: data,
      })
        .then((rsp) => {
          this.close();
          if (rsp.err === "ok") {
            this.$router.push("/book/" + this.book.id);
            location.reload();
            this.$alert("success", this.$t("message.settingSuccess"));
          } else {
            this.$alert("error", rsp.msg);
          }
        })
        .finally(() => {
          this.referSettingId = null;
        });
    },
    truncateText(value, maxLength = 14) {
      if (value === null || value === undefined) return "";
      const text = String(value);
      if (text.length <= maxLength) return text;
      return text.slice(0, maxLength) + "...";
    },
  },
};
</script>

<style scoped>
.refer-dialog-toolbar {
  border-radius: var(--at-radius-dialog, 12px) var(--at-radius-dialog, 12px) 0 0 !important;
}
.provider-chip--green {
  background-color: var(--at-color-brand-green);
}
.provider-chip--nav {
  background-color: var(--at-color-nav-bg);
}
.chip-ellipsis {
  max-width: 150px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
