<template>
  <div
    v-if="hasAny"
    class="book-social-info d-flex flex-wrap align-center mt-1"
  >
    <v-chip
      v-if="stats.reading_count > 0"
      size="small"
      variant="outlined"
      class="mr-2 mb-1"
    >
      <v-icon size="small" start>mdi-book-open-page-variant-outline</v-icon>
      {{ $t("book.readingCount", { count: stats.reading_count }) }}
    </v-chip>
    <v-chip
      v-if="stats.finished_count > 0"
      size="small"
      variant="outlined"
      class="mr-2 mb-1"
    >
      <v-icon size="small" start>mdi-book-check-outline</v-icon>
      {{ $t("book.finishedCount", { count: stats.finished_count }) }}
    </v-chip>
    <v-chip
      v-if="stats.favorite_count > 0"
      size="small"
      variant="outlined"
      class="mr-2 mb-1"
    >
      <v-icon size="small" start>mdi-heart</v-icon>
      {{ $t("book.favoriteCount", { count: stats.favorite_count }) }}
    </v-chip>
    <v-chip
      v-if="stats.recommend_count > 0"
      size="small"
      variant="outlined"
      class="mr-2 mb-1"
    >
      <v-icon size="small" start>mdi-thumb-up</v-icon>
      {{ $t("book.recommendCount", { count: stats.recommend_count }) }}
    </v-chip>
    <v-chip v-if="stateText" size="small" variant="outlined" class="mb-1">
      <v-icon size="small" start>{{ stateIcon }}</v-icon>
      {{ stateText }}
    </v-chip>
    <v-chip
      v-if="wordCountText"
      size="small"
      variant="outlined"
      class="mb-1"
    >
      <word-count-icon class="mr-1" />
      {{ wordCountText }}
    </v-chip>
  </div>
</template>

<script>
import WordCountIcon from "~/components/WordCountIcon.vue";

export default {
  components: { WordCountIcon },
  props: {
    bookId: {
      type: [Number, String],
      required: true,
    },
    stateText: {
      type: String,
      default: "",
    },
    stateIcon: {
      type: String,
      default: "mdi-book-open",
    },
    wordCountText: {
      type: String,
      default: "",
    },
  },
  data() {
    return {
      stats: {
        reading_count: 0,
        finished_count: 0,
        favorite_count: 0,
        recommend_count: 0,
      },
    };
  },
  computed: {
    hasAny() {
      return (
        this.stats.reading_count > 0 ||
        this.stats.finished_count > 0 ||
        this.stats.favorite_count > 0 ||
        this.stats.recommend_count > 0 ||
        !!this.stateText ||
        !!this.wordCountText
      );
    },
  },
  watch: {
    bookId: {
      immediate: true,
      handler() {
        this.load();
      },
    },
  },
  methods: {
    async load() {
      if (!this.bookId) return;
      try {
        const rsp = await this.$backend(`/book/${this.bookId}/social-stats`);
        if (rsp.err === "ok") {
          this.stats = {
            reading_count: rsp.reading_count || 0,
            finished_count: rsp.finished_count || 0,
            favorite_count: rsp.favorite_count || 0,
            recommend_count: rsp.recommend_count || 0,
          };
        }
      } catch (e) {
        // 非关键信息，静默失败即可，不影响页面其它部分
      }
    },
    refresh() {
      this.load();
    },
    // 当前用户自己刚切换了阅读状态时调用：不重新查后台，直接按状态变化量修正本地计数，
    // 立即反映到"在读/读完"人数上。oldState/newState 对应后端 READ_STATE_UNREAD(0) /
    // READING(1) / FINISHED(2)，见 webserver/models.py。
    applyReadStateDelta(oldState, newState) {
      const READING = 1;
      const FINISHED = 2;
      if (oldState === newState) return;
      if (oldState === READING)
        this.stats.reading_count = Math.max(0, this.stats.reading_count - 1);
      if (oldState === FINISHED)
        this.stats.finished_count = Math.max(0, this.stats.finished_count - 1);
      if (newState === READING) this.stats.reading_count += 1;
      if (newState === FINISHED) this.stats.finished_count += 1;
    },
  },
};
</script>
