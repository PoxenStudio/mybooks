export default {
  data() {
    return {
      favoriteLoading: false,
      wantsLoading: false,
      readingStateLoading: false,
    };
  },
  computed: {
    readingStateButtonText: function () {
      if (!this.book.state) return this.$t("readingState.setReading");
      const readState = this.book.state.read_state;
      if (readState === 0) {
        return this.$t("readingState.setReading");
      } else if (readState === 1) {
        return this.$t("readingState.setDone");
      } else {
        return this.$t("readingState.setUnRead");
      }
    },
    readingStateText: function () {
      if (!this.book.state) return "";
      if (this.book.state.read_state === this.READING_STATE.READING)
        return this.readingDaysText;
      if (this.book.state.read_state === this.READING_STATE.FINISHED)
        return this.completedReadingText;
      return "";
    },
    readingStateIcon: function () {
      if (
        this.book.state &&
        this.book.state.read_state === this.READING_STATE.FINISHED
      )
        return "mdi-check";
      return "mdi-book-open";
    },
    readingDaysText: function () {
      if (!this.book.state || !this.book.state.read_date) return "";

      const readDate = new Date(this.book.state.read_date);
      const today = new Date();
      const diffTime = Math.abs(today - readDate);
      const diffDays = Math.ceil(diffTime / (1000 * 60 * 60 * 24));

      if (diffDays <= 1) {
        return this.$t("readingState.readingWithinOneDay");
      } else {
        return this.$t("readingState.readingDays", { days: diffDays });
      }
    },
    completedReadingText: function () {
      if (!this.book.state || !this.book.state.read_date) return "";

      const readDate = new Date(this.book.state.read_date);
      const dateStr = readDate.toLocaleDateString();
      return this.$t("readingState.completedReading", { date: dateStr });
    },
  },
  methods: {
    async toggleFavorite() {
      if (this.favoriteLoading) return;
      this.favoriteLoading = true;
      try {
        const newFavoriteStatus = !this.isFavorite;
        const response = await this.$backend(`/book/${this.book.id}/favorite`, {
          method: "POST",
          body: JSON.stringify({ favorite: newFavoriteStatus }),
        });

        if (response.err === "ok") {
          if (!this.book.state) {
            this.book.state = {};
          }
          this.book.state.favorite = newFavoriteStatus ? 1 : 0;
          this.book.state.favorite_date = newFavoriteStatus
            ? new Date().toISOString()
            : null;

          const message = newFavoriteStatus
            ? this.$t("message.favorited")
            : this.$t("message.unfavorited");
          this.$alert("success", message);
        } else {
          this.$alert(
            "error",
            response.msg || this.$t("message.operationFailed"),
          );
        }
      } catch (error) {
        console.error("收藏操作失败:", error);
        this.$alert("error", this.$t("message.networkError"));
      } finally {
        this.favoriteLoading = false;
      }
    },
    async toggleWants() {
      if (this.wantsLoading) return;

      this.wantsLoading = true;
      try {
        const newWantsStatus = !this.isWants;
        const response = await this.$backend(`/book/${this.book.id}/wants`, {
          method: "POST",
          body: JSON.stringify({ wants: newWantsStatus }),
        });

        if (response.err === "ok") {
          if (!this.book.state) {
            this.book.state = {};
          }
          this.book.state.wants = newWantsStatus ? 1 : 0;
          this.book.state.wants_date = newWantsStatus
            ? new Date().toISOString()
            : null;

          const message = newWantsStatus
            ? this.$t("message.addedToWants")
            : this.$t("message.removedFromWants");
          this.$alert("success", message);
        } else {
          this.$alert(
            "error",
            response.msg || this.$t("message.operationFailed"),
          );
        }
      } catch (error) {
        console.error("待读操作失败:", error);
        this.$alert("error", this.$t("message.networkError"));
      } finally {
        this.wantsLoading = false;
      }
    },
    async handleReadingStateChange() {
      if (this.readingStateLoading) return;

      this.readingStateLoading = true;
      try {
        let newReadState;
        let successMessage;
        const oldReadState = this.book.state
          ? this.book.state.read_state
          : this.READING_STATE.UNREAD;

        if (
          !this.book.state ||
          this.book.state.read_state === this.READING_STATE.UNREAD
        ) {
          newReadState = this.READING_STATE.READING;
          successMessage = this.$t("message.setToReading");
        } else if (this.book.state.read_state === this.READING_STATE.READING) {
          newReadState = this.READING_STATE.FINISHED;
          successMessage = this.$t("message.markedAsRead");
        } else if (this.book.state.read_state === this.READING_STATE.FINISHED) {
          newReadState = this.READING_STATE.UNREAD;
          successMessage = this.$t("message.markedAsUnread");
        }

        const response = await this.$backend(
          `/book/${this.book.id}/readstate`,
          {
            method: "POST",
            body: JSON.stringify({ read_state: newReadState }),
          },
        );

        if (response.err === "ok") {
          if (!this.book.state) {
            this.book.state = {};
          }
          this.book.state.read_state = newReadState;
          this.book.state.read_date = new Date().toISOString();
          if (newReadState === this.READING_STATE.READING) {
            this.book.state.wants = 0;
          }
          this.$refs.socialInfo?.applyReadStateDelta(
            oldReadState,
            newReadState,
          );

          this.$alert("success", successMessage);
        } else {
          this.$alert(
            "error",
            response.msg || this.$t("message.operationFailed"),
          );
        }
      } catch (error) {
        console.error("设置阅读状态失败:", error);
        this.$alert("error", this.$t("message.networkError"));
      } finally {
        this.readingStateLoading = false;
      }
    },
  },
};
