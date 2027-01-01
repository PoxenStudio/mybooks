<template>
  <AppDialog
    v-model="visible"
    type="action"
    :title="$t('annotations.weread.title')"
    icon="mdi-notebook-plus-outline"
    color="primary"
    :persistent="busy"
    :dismiss-disabled="busy"
    :confirm-disabled="busy"
    :scrollable="true"
    :hide-footer-button="true"
    :max-width="isMobile ? '100vw' : 720"
    :width="isMobile ? '100vw' : undefined"
    card-class="weread-dialog-card"
    :dismiss-label="$t('annotations.weread.close')"
  >
    <div class="weread-dialog-body">
      <template v-if="successResult">
        <div class="result-box">
          <v-icon size="44" color="success" class="result-icon">mdi-check-circle-outline</v-icon>
          <h3 class="result-title">{{ $t("annotations.weread.importSuccessTitle") }}</h3>
          <p class="result-summary">
            {{
              $t("annotations.weread.importSuccessSummary", {
                imported: successResult.imported,
                reused: successResult.reused,
              })
            }}
          </p>
          <p class="result-skipped">
            {{
              $t("annotations.weread.importSuccessSkipped", {
                noMatch: successResult.skipped.no_match || 0,
                ambiguous: successResult.skipped.ambiguous || 0,
                error: successResult.skipped.error || 0,
                empty: successResult.skipped.skipped_empty || 0,
              })
            }}
          </p>
          <div class="result-actions">
            <v-btn color="primary" variant="tonal" @click="viewAnnotations">
              {{ $t("annotations.weread.viewAnnotations") }}
            </v-btn>
          </div>
        </div>
      </template>

      <template v-else>
        <section class="weread-section">
          <div class="section-head">
            <h3 class="section-title">{{ $t("annotations.weread.accountTitle") }}</h3>
            <span v-if="connState === 'connected' && !showKeyInput" class="conn-badge connected">
              <v-icon size="14">mdi-check-circle</v-icon>
              {{ $t("annotations.weread.connected") }}
            </span>
            <span v-else-if="connState === 'invalid'" class="conn-badge invalid">
              <v-icon size="14">mdi-alert-circle-outline</v-icon>
              {{ $t("annotations.weread.invalid") }}
            </span>
          </div>

          <div v-if="statusLoading" class="status-row">
            <v-progress-circular indeterminate size="20" width="2"></v-progress-circular>
            <span>{{ $t("annotations.weread.statusLoading") }}</span>
          </div>

          <div v-else-if="statusError" class="inline-alert error">
            <span>{{ statusError }}</span>
            <v-btn variant="text" size="small" color="primary" @click="loadStatus">
              {{ $t("annotations.books.retry") }}
            </v-btn>
          </div>

          <div v-else-if="!enabled" class="inline-alert warning">
            <v-icon size="18">mdi-information-outline</v-icon>
            <span>
              {{
                !wereadEnabled
                  ? $t("annotations.errors.wereadDisabled")
                  : $t("annotations.errors.syncDisabled")
              }}
            </span>
          </div>

          <template v-else>
            <div v-if="connState === 'invalid'" class="inline-alert error">
              <v-icon size="18">mdi-alert-circle-outline</v-icon>
              <span>{{ $t("annotations.errors.authFailed") }}</span>
            </div>

            <div v-if="showKeyInput || connState !== 'connected'" class="key-form">
              <v-text-field
                v-model="apiKey"
                :label="$t('annotations.weread.apiKeyLabel')"
                :hint="$t('annotations.weread.apiKeyHint')"
                persistent-hint
                type="password"
                autocomplete="off"
                variant="outlined"
                density="compact"
                prepend-inner-icon="mdi-key-outline"
                :disabled="connecting"
                :error-messages="keyError"
                @keyup.enter="verifyKey"
              ></v-text-field>
              <div class="key-actions">
                <v-btn
                  color="primary"
                  size="small"
                  :loading="connecting"
                  :disabled="connecting || !apiKey.trim()"
                  @click="verifyKey"
                >
                  {{ $t("annotations.weread.verify") }}
                </v-btn>
                <a
                  class="helper-link"
                  href="https://weread.qq.com/r/weread-skills"
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {{ $t("annotations.weread.getKeyLink") }}
                </a>
                <v-btn
                  v-if="connState === 'connected' && showKeyInput"
                  variant="text"
                  size="small"
                  :disabled="connecting"
                  @click="cancelChangeKey"
                >
                  {{ $t("common.cancel") }}
                </v-btn>
              </div>
            </div>

            <div v-else class="conn-summary">
              <div class="conn-meta">
                <div><span class="conn-label">{{ $t("annotations.weread.maskLabel") }}</span><code class="conn-mask">{{ connMask }}</code></div>
                <div><span class="conn-label">{{ $t("annotations.weread.connectedAt") }}</span>{{ formatTime(connectedAt) }}</div>
                <div><span class="conn-label">{{ $t("annotations.weread.lastVerifiedAt") }}</span>{{ formatTime(lastVerifiedAt) }}</div>
              </div>
              <div class="conn-actions">
                <v-btn
                  variant="tonal"
                  size="small"
                  prepend-icon="mdi-notebook-plus-outline"
                  :loading="loadingNotebooks"
                  :disabled="busy"
                  @click="pullNotebooks(true)"
                >
                  {{ $t("annotations.weread.pullList") }}
                </v-btn>
                <v-btn variant="text" size="small" :disabled="busy" @click="startChangeKey">
                  {{ $t("annotations.weread.changeKey") }}
                </v-btn>
                <v-btn
                  variant="text"
                  size="small"
                  color="deep-orange-darken-3"
                  :disabled="busy"
                  @click="confirmDisconnect = true"
                >
                  {{ $t("annotations.weread.disconnect") }}
                </v-btn>
              </div>
            </div>

            <div v-if="confirmDisconnect" class="inline-confirm">
              <p class="confirm-text">{{ $t("annotations.weread.disconnectConfirm") }}</p>
              <div class="confirm-actions">
                <v-btn
                  size="small"
                  color="deep-orange-darken-3"
                  variant="tonal"
                  :loading="disconnecting"
                  :disabled="busy"
                  @click="disconnect"
                >
                  {{ $t("annotations.weread.disconnectConfirmButton") }}
                </v-btn>
                <v-btn variant="text" size="small" :disabled="disconnecting" @click="confirmDisconnect = false">
                  {{ $t("common.cancel") }}
                </v-btn>
              </div>
            </div>
          </template>
        </section>

        <section v-if="enabled && connState === 'connected'" class="weread-section">
          <div class="section-head">
            <h3 class="section-title">{{ $t("annotations.weread.listTitle") }}</h3>
            <span v-if="notebooksLoaded" class="list-stats">
              {{
                $t("annotations.weread.listStats", {
                  books: totalBooks,
                  notes: totalNotes,
                })
              }}
            </span>
          </div>

          <div v-if="notebooksError" class="inline-alert error">
            <span>{{ notebooksError }}</span>
            <v-btn variant="text" size="small" color="primary" @click="pullNotebooks(true)">
              {{ $t("annotations.books.retry") }}
            </v-btn>
          </div>
          <div v-if="notice" class="inline-alert info">
            <v-icon size="18">mdi-information-outline</v-icon>
            <span>{{ notice }}</span>
          </div>

          <div v-if="!notebooksLoaded && !loadingNotebooks && !notebooksError" class="empty-hint">
            {{ $t("annotations.weread.pullHint") }}
          </div>

          <template v-if="loadingNotebooks && !notebooks.length">
            <div class="list-skeleton" aria-busy="true">
              <div v-for="n in 3" :key="n" class="skeleton-row">
                <div class="skeleton-cover"></div>
                <div class="skeleton-lines">
                  <div class="skeleton-line short"></div>
                  <div class="skeleton-line"></div>
                </div>
              </div>
            </div>
          </template>

          <template v-else-if="notebooks.length">
            <div class="list-toolbar">
              <v-text-field
                v-model="searchText"
                :placeholder="$t('annotations.weread.searchPlaceholder')"
                :aria-label="$t('annotations.weread.searchPlaceholder')"
                variant="outlined"
                density="compact"
                hide-details
                prepend-inner-icon="mdi-magnify"
                clearable
                class="search-field"
              ></v-text-field>
              <div class="status-chips" role="group" :aria-label="$t('annotations.weread.matchFilterLabel')">
                <button
                  v-for="item in statusOptions"
                  :key="item.value"
                  type="button"
                  class="filter-chip"
                  :class="{ active: statusFilter === item.value }"
                  :aria-pressed="statusFilter === item.value ? 'true' : 'false'"
                  @click="statusFilter = item.value"
                >
                  {{ item.label }}
                </button>
              </div>
            </div>
            <p class="filter-hint">
              {{
                $t("annotations.weread.filterHint", {
                  loaded: notebooks.length,
                  total: totalBooks || notebooks.length,
                  hidden: hiddenCount,
                })
              }}
            </p>

            <div v-if="!filteredNotebooks.length" class="empty-hint">
              {{ $t("annotations.weread.filterEmpty") }}
            </div>

            <div v-else class="notebook-list">
              <button
                v-for="book in filteredNotebooks"
                :key="book.weread_book_id"
                type="button"
                class="notebook-row"
                :class="{ selected: book.weread_book_id === selectedId }"
                @click="selectNotebook(book)"
              >
                <div class="notebook-cover-wrap">
                  <v-img
                    v-if="book.cover && !failedCovers[book.weread_book_id]"
                    :src="book.cover"
                    :alt="book.title"
                    class="notebook-cover"
                    cover
                    @error="markCoverFailed(book.weread_book_id)"
                  ></v-img>
                  <div v-else class="notebook-cover-placeholder" aria-hidden="true">
                    <v-icon size="20">mdi-book-outline</v-icon>
                  </div>
                </div>
                <div class="notebook-meta">
                  <div class="notebook-title-line">
                    <span class="notebook-title">{{ book.title }}</span>
                    <span class="match-chip" :class="matchClass(book.match.status)">
                      {{ matchLabel(book.match) }}
                    </span>
                  </div>
                  <div class="notebook-author">{{ book.author || $t("annotations.books.unknownAuthor") }}</div>
                  <div class="notebook-counts">
                    {{
                      $t("annotations.weread.countsLine", {
                        highlight: book.note_count || 0,
                        idea: book.review_count || 0,
                        bookmark: book.bookmark_count || 0,
                      })
                    }}
                  </div>
                  <div class="notebook-progress">
                    {{ $t("annotations.weread.progress", { percent: book.reading_progress || 0 }) }}
                  </div>
                </div>
              </button>
              <div class="load-more-row">
                <v-btn
                  v-if="hasMore"
                  variant="text"
                  block
                  size="small"
                  :loading="loadingMore"
                  :disabled="loadingMore || loadingNotebooks || busy"
                  @click="pullNotebooks(false)"
                >
                  {{ $t("annotations.weread.loadMore") }}
                </v-btn>
              </div>
            </div>

            <div v-if="selectedBook" class="match-area">
              <template v-if="selectedBook.match.status === 'matched'">
                <div class="match-summary">
                  <div>
                    <p class="match-title">{{ $t("annotations.weread.matchedLocal") }}</p>
                    <p class="match-local">
                      {{
                        (selectedBook.match.book && selectedBook.match.book.title) ||
                        $t("annotations.books.untitled")
                      }}
                    </p>
                    <p class="match-desc">
                      {{
                        (selectedBook.match.book && selectedBook.match.book.author) ||
                        $t("annotations.books.unknownAuthor")
                      }}
                      <template v-if="selectedBook.match.book && (selectedBook.match.book.formats || []).length">
                        · {{ selectedBook.match.book.formats.join(" / ") }}
                      </template>
                      · {{ $t("annotations.weread.matchMethod." + selectedBook.match.method) }}
                    </p>
                    <p class="match-desc">
                      {{ $t("annotations.weread.matchedBookId", { id: selectedBook.match.book_id }) }}
                    </p>
                  </div>
                  <v-btn variant="text" size="small" :disabled="busy" @click="toggleLibrarySearch">
                    {{ $t("annotations.weread.changeMatch") }}
                  </v-btn>
                </div>
                <v-btn
                  color="primary"
                  block
                  :loading="previewLoading"
                  :disabled="busy"
                  @click="startPreview"
                >
                  {{ $t("annotations.weread.importToLibrary") }}
                </v-btn>
              </template>

              <template v-else>
                <p class="match-title">
                  {{
                    selectedBook.match.status === "ambiguous"
                      ? $t("annotations.weread.ambiguousTitle")
                      : $t("annotations.weread.unmatchedTitle")
                  }}
                </p>
                <p class="match-desc">
                  {{
                    selectedBook.match.status === "ambiguous"
                      ? $t("annotations.weread.ambiguousDesc")
                      : unmatchedReason(selectedBook.match.reason)
                  }}
                </p>
                <div v-if="selectedBook.match.candidates && selectedBook.match.candidates.length" class="candidate-list">
                  <button
                    v-for="candidate in selectedBook.match.candidates"
                    :key="candidate.book_id"
                    type="button"
                    class="candidate-row"
                    :disabled="!candidate.has_epub || busy"
                    @click="chooseCandidate(candidate)"
                  >
                    <span class="candidate-title">{{ candidate.title || $t("annotations.books.untitled") }}</span>
                    <span class="candidate-author">{{ candidate.author || $t("annotations.books.unknownAuthor") }}</span>
                    <span class="candidate-formats">
                      {{ (candidate.formats || []).join(" / ") || "—" }}
                      <template v-if="!candidate.has_epub"> · {{ $t("annotations.weread.noEpubOption") }}</template>
                    </span>
                  </button>
                </div>
                <v-btn variant="tonal" size="small" :disabled="busy" @click="toggleLibrarySearch">
                  {{ $t("annotations.weread.chooseBook") }}
                </v-btn>
              </template>

              <div v-if="librarySearchOpen" class="library-search">
                <div class="library-search-row">
                  <v-text-field
                    v-model="libraryQuery"
                    :placeholder="$t('annotations.weread.librarySearchPlaceholder')"
                    :aria-label="$t('annotations.weread.librarySearchPlaceholder')"
                    variant="outlined"
                    density="compact"
                    hide-details
                    clearable
                    :disabled="librarySearching || busy"
                    @keyup.enter="searchLibrary"
                  ></v-text-field>
                  <v-btn
                    variant="tonal"
                    color="primary"
                    size="small"
                    :loading="librarySearching"
                    :disabled="librarySearching || busy"
                    @click="searchLibrary"
                  >
                    {{ $t("annotations.weread.searchLibrary") }}
                  </v-btn>
                </div>
                <div v-if="libraryError" class="inline-alert error">
                  <span>{{ libraryError }}</span>
                </div>
                <div v-else-if="librarySearching && !libraryResults.length" class="empty-hint">
                  {{ $t("annotations.weread.librarySearching") }}
                </div>
                <div v-else-if="librarySearched && !libraryResults.length" class="empty-hint">
                  {{ $t("annotations.weread.libraryEmpty") }}
                </div>
                <div v-else-if="libraryResults.length" class="candidate-list">
                  <button
                    v-for="item in libraryResults"
                    :key="item.book_id"
                    type="button"
                    class="candidate-row"
                    :disabled="!item.has_epub || busy"
                    @click="chooseCandidate(item)"
                  >
                    <span class="candidate-title">{{ item.title || $t("annotations.books.untitled") }}</span>
                    <span class="candidate-author">{{ item.author || $t("annotations.books.unknownAuthor") }}</span>
                    <span class="candidate-formats">
                      {{ (item.formats || []).join(" / ") || "—" }}
                      <template v-if="!item.has_epub"> · {{ $t("annotations.weread.noEpubOption") }}</template>
                    </span>
                  </button>
                </div>
              </div>
            </div>

            <div v-if="actionError" class="inline-alert error">
              <v-icon size="18">mdi-alert-circle-outline</v-icon>
              <span>{{ actionError }}</span>
            </div>
          </template>

          <div v-if="selectedBook && (previewLoading || preview || previewError)" class="preview-area">
            <div v-if="previewLoading" class="status-row">
              <v-progress-circular indeterminate size="20" width="2"></v-progress-circular>
              <span>{{ $t("annotations.weread.previewLoading") }}</span>
            </div>
            <div v-else-if="previewError" class="inline-alert error">
              <v-icon size="18">mdi-alert-circle-outline</v-icon>
              <span>{{ previewError }}</span>
              <v-btn variant="text" size="small" color="primary" :disabled="busy" @click="startPreview">
                {{ $t("annotations.weread.repreview") }}
              </v-btn>
            </div>
            <template v-else-if="preview">
              <div class="preview-head">
                <h4 class="preview-title">{{ $t("annotations.weread.previewTitle") }}</h4>
                <v-btn variant="text" size="small" :disabled="busy" @click="startPreview">
                  {{ $t("annotations.weread.repreview") }}
                </v-btn>
              </div>
              <div class="preview-stats">
                <span class="stat-chip">{{ $t("annotations.weread.statTotal", { n: preview.summary.total }) }}</span>
                <span class="stat-chip ok">{{ $t("annotations.weread.statOk", { n: preview.summary.ok }) }}</span>
                <span class="stat-chip">{{ $t("annotations.weread.statReused", { n: preview.summary.reused }) }}</span>
                <span class="stat-chip">{{ $t("annotations.weread.statDegraded", { n: preview.summary.degraded }) }}</span>
                <span class="stat-chip warning">{{ $t("annotations.weread.statAmbiguous", { n: preview.summary.ambiguous }) }}</span>
                <span class="stat-chip">{{ $t("annotations.weread.statNoMatch", { n: preview.summary.no_match }) }}</span>
                <span class="stat-chip danger">{{ $t("annotations.weread.statError", { n: preview.summary.error }) }}</span>
                <span class="stat-chip">{{ $t("annotations.weread.statEmpty", { n: preview.summary.skipped_empty }) }}</span>
              </div>
              <p class="preview-kinds">
                {{
                  $t("annotations.weread.kindsLine", {
                    highlight: preview.summary.kinds.highlight || 0,
                    highlightNote: preview.summary.kinds.note || 0,
                    chapter: preview.summary.kinds.chapter_comment || 0,
                    review: preview.summary.kinds.book_review || 0,
                  })
                }}
              </p>
              <div v-if="problemItems.length" class="problem-list">
                <p class="problem-title">{{ $t("annotations.weread.problemTitle") }}</p>
                <div v-for="item in problemItems" :key="item.id" class="problem-row">
                  <span class="problem-text">{{ item.text_preview || "—" }}</span>
                  <span v-if="item.chapter_hint" class="problem-chapter">{{ item.chapter_hint }}</span>
                  <span class="problem-reason">{{ problemReason(item) }}</span>
                </div>
              </div>
              <div class="ambiguous-option">
                <p class="option-label">{{ $t("annotations.weread.ambiguousOption") }}</p>
                <v-radio-group v-model="onAmbiguous" inline hide-details density="compact" @update:model-value="markPreviewStale">
                  <v-radio value="error" :label="$t('annotations.weread.ambiguousSkip')"></v-radio>
                  <v-radio value="first_match" :label="$t('annotations.weread.ambiguousFirst')"></v-radio>
                </v-radio-group>
              </div>
              <p v-if="previewStale" class="stale-hint">{{ $t("annotations.weread.previewStale") }}</p>
              <v-btn
                color="primary"
                block
                :loading="importing"
                :disabled="busy || previewStale || !preview.summary.ok"
                @click="confirmImport"
              >
                {{ $t("annotations.weread.confirmImport", { count: preview.summary.ok }) }}
              </v-btn>
              <p v-if="!preview.summary.ok" class="empty-hint">
                {{ $t("annotations.weread.noImportableHint") }}
              </p>
            </template>
          </div>
        </section>

        <div v-if="actionError && !selectedBook" class="inline-alert error">
          <v-icon size="18">mdi-alert-circle-outline</v-icon>
          <span>{{ actionError }}</span>
        </div>
      </template>
    </div>

  </AppDialog>
</template>

<script>
import AppDialog from "~/components/AppDialog.vue";
import { errorText } from "~/utils/wereadErrors";

export default {
  name: "WereadImportDialog",
  components: { AppDialog },
  props: {
    modelValue: { type: Boolean, default: false },
  },
  emits: ["update:modelValue", "imported", "view"],
  data() {
    return {
      statusLoading: false,
      statusError: "",
      enabled: false,
      syncEnabled: false,
      wereadEnabled: false,
      connState: "none",
      connMask: "",
      connectedAt: 0,
      lastVerifiedAt: 0,
      lastErrorCode: "",
      apiKey: "",
      keyError: "",
      showKeyInput: false,
      connecting: false,
      confirmDisconnect: false,
      disconnecting: false,
      notebooks: [],
      notebooksLoaded: false,
      loadingNotebooks: false,
      loadingMore: false,
      hasMore: false,
      nextLastSort: 0,
      totalBooks: 0,
      totalNotes: 0,
      notice: "",
      notebooksError: "",
      searchText: "",
      statusFilter: "",
      selectedId: "",
      failedCovers: {},
      librarySearchOpen: false,
      libraryQuery: "",
      libraryResults: [],
      librarySearching: false,
      librarySearched: false,
      libraryError: "",
      matching: false,
      onAmbiguous: "error",
      previewLoading: false,
      preview: null,
      previewStale: false,
      previewError: "",
      importing: false,
      successResult: null,
      actionError: "",
      requestSeq: 0,
    };
  },
  computed: {
    visible: {
      get() {
        return this.modelValue;
      },
      set(value) {
        this.$emit("update:modelValue", value);
      },
    },
    isMobile() {
      return this.$vuetify?.display?.smAndDown || false;
    },
    busy() {
      return (
        this.connecting ||
        this.disconnecting ||
        this.loadingNotebooks ||
        this.loadingMore ||
        this.matching ||
        this.previewLoading ||
        this.importing
      );
    },
    statusOptions() {
      return [
        { value: "", label: this.$t("annotations.weread.filterAll") },
        { value: "matched", label: this.$t("annotations.weread.filterMatched") },
        { value: "ambiguous", label: this.$t("annotations.weread.filterAmbiguous") },
        { value: "unmatched", label: this.$t("annotations.weread.filterUnmatched") },
      ];
    },
    filteredNotebooks() {
      const keyword = (this.searchText || "").trim().toLowerCase();
      return this.notebooks.filter((book) => {
        if (this.statusFilter && book.match.status !== this.statusFilter) return false;
        if (!keyword) return true;
        return (
          (book.title || "").toLowerCase().includes(keyword) ||
          (book.author || "").toLowerCase().includes(keyword)
        );
      });
    },
    hiddenCount() {
      return this.notebooks.length - this.filteredNotebooks.length;
    },
    selectedBook() {
      return this.notebooks.find((book) => book.weread_book_id === this.selectedId) || null;
    },
    problemItems() {
      if (!this.preview) return [];
      return (this.preview.items || []).filter((item) => item.status !== "ok" || item.degraded);
    },
  },
  watch: {
    modelValue(value) {
      if (value) {
        this.resetOnOpen();
        this.loadStatus();
      } else {
        this.confirmDisconnect = false;
        this.keyError = "";
        this.actionError = "";
      }
    },
  },
  methods: {
    resetOnOpen() {
      this.statusError = "";
      this.apiKey = "";
      this.keyError = "";
      this.showKeyInput = false;
      this.notebooks = [];
      this.notebooksLoaded = false;
      this.hasMore = false;
      this.nextLastSort = 0;
      this.totalBooks = 0;
      this.totalNotes = 0;
      this.notice = "";
      this.notebooksError = "";
      this.searchText = "";
      this.statusFilter = "";
      this.selectedId = "";
      this.failedCovers = {};
      this.librarySearchOpen = false;
      this.libraryQuery = "";
      this.libraryResults = [];
      this.librarySearched = false;
      this.libraryError = "";
      this.preview = null;
      this.previewStale = false;
      this.previewError = "";
      this.previewLoading = false;
      this.successResult = null;
      this.actionError = "";
      this.confirmDisconnect = false;
      this.onAmbiguous = "error";
    },
    async loadStatus() {
      this.statusLoading = true;
      this.statusError = "";
      try {
        const rsp = await this.$backend("/user/weread/status");
        if (rsp.err && rsp.err !== "ok") {
          this.statusError = errorText(this, rsp);
          return;
        }
        this.enabled = !!rsp.enabled;
        this.syncEnabled = !!rsp.sync_enabled;
        this.wereadEnabled = rsp.weread_enabled !== false;
        this.connState = rsp.state || "none";
        this.connMask = rsp.mask || "";
        this.connectedAt = rsp.connected_at || 0;
        this.lastVerifiedAt = rsp.last_verified_at || 0;
        this.lastErrorCode = rsp.last_error_code || "";
        if (this.connState !== "connected") {
          this.showKeyInput = true;
        }
      } catch (err) {
        this.statusError = errorText(this, { err: "exception", msg: err?.message });
      } finally {
        this.statusLoading = false;
      }
    },
    async verifyKey() {
      if (this.busy || !this.apiKey.trim()) return;
      this.connecting = true;
      this.keyError = "";
      this.actionError = "";
      try {
        const rsp = await this.$backend("/user/weread/connect", {
          method: "POST",
          body: JSON.stringify({ api_key: this.apiKey }),
        });
        if (rsp.err && rsp.err !== "ok") {
          this.keyError = errorText(this, rsp);
          return;
        }
        this.connState = rsp.state || "connected";
        this.connMask = rsp.mask || "";
        this.connectedAt = rsp.connected_at || 0;
        this.lastVerifiedAt = rsp.last_verified_at || 0;
        this.lastErrorCode = rsp.last_error_code || "";
        this.enabled = rsp.enabled !== false;
        this.syncEnabled = rsp.sync_enabled !== false;
        this.apiKey = "";
        this.showKeyInput = false;
        this.clearWorkspace();
      } catch (err) {
        this.keyError = errorText(this, { err: "exception", msg: err?.message });
      } finally {
        this.connecting = false;
      }
    },
    startChangeKey() {
      this.showKeyInput = true;
      this.apiKey = "";
      this.keyError = "";
    },
    cancelChangeKey() {
      this.showKeyInput = false;
      this.apiKey = "";
      this.keyError = "";
    },
    async disconnect() {
      if (this.busy) return;
      this.disconnecting = true;
      try {
        const rsp = await this.$backend("/user/weread/disconnect", {
          method: "POST",
          body: JSON.stringify({}),
        });
        if (rsp.err && rsp.err !== "ok") {
          this.actionError = errorText(this, rsp);
          return;
        }
        this.connState = "none";
        this.connMask = "";
        this.connectedAt = 0;
        this.lastVerifiedAt = 0;
        this.lastErrorCode = "";
        this.showKeyInput = true;
        this.apiKey = "";
        this.confirmDisconnect = false;
        this.clearWorkspace();
      } catch (err) {
        this.actionError = errorText(this, { err: "exception", msg: err?.message });
      } finally {
        this.disconnecting = false;
      }
    },
    clearWorkspace() {
      this.notebooks = [];
      this.notebooksLoaded = false;
      this.hasMore = false;
      this.nextLastSort = 0;
      this.totalBooks = 0;
      this.totalNotes = 0;
      this.notice = "";
      this.notebooksError = "";
      this.selectedId = "";
      this.librarySearchOpen = false;
      this.libraryResults = [];
      this.librarySearched = false;
      this.preview = null;
      this.previewStale = false;
      this.previewError = "";
      this.actionError = "";
      this.successResult = null;
    },
    async pullNotebooks(reset) {
      if (this.busy) return;
      if (!reset && !this.hasMore) return;
      const seq = ++this.requestSeq;
      if (reset) {
        this.loadingNotebooks = true;
        this.notebooksError = "";
      } else {
        this.loadingMore = true;
      }
      const params = new URLSearchParams();
      params.set("count", "20");
      if (!reset && this.nextLastSort) params.set("last_sort", String(this.nextLastSort));
      try {
        const rsp = await this.$backend(`/user/weread/notebooks?${params.toString()}`);
        if (seq !== this.requestSeq) return;
        if (rsp.err && rsp.err !== "ok") {
          this.notebooksError = errorText(this, rsp);
          if (rsp.err === "weread.auth_failed") {
            this.connState = "invalid";
            this.showKeyInput = true;
          }
          return;
        }
        const incoming = Array.isArray(rsp.books) ? rsp.books : [];
        if (reset) {
          this.notebooks = incoming;
        } else {
          const known = new Set(this.notebooks.map((book) => book.weread_book_id));
          this.notebooks = this.notebooks.concat(incoming.filter((book) => !known.has(book.weread_book_id)));
        }
        this.notebooksLoaded = true;
        this.hasMore = !!rsp.has_more;
        this.nextLastSort = rsp.next_last_sort || 0;
        this.totalBooks = rsp.total_book_count || incoming.length;
        this.totalNotes = rsp.total_note_count || 0;
        this.notice = rsp.notice || "";
        if (this.selectedId && !this.notebooks.some((book) => book.weread_book_id === this.selectedId)) {
          this.selectedId = "";
        }
      } catch (err) {
        if (seq !== this.requestSeq) return;
        this.notebooksError = errorText(this, { err: "exception", msg: err?.message });
      } finally {
        if (seq === this.requestSeq) {
          this.loadingNotebooks = false;
          this.loadingMore = false;
        }
      }
    },
    markCoverFailed(id) {
      this.failedCovers = { ...this.failedCovers, [id]: true };
    },
    selectNotebook(book) {
      if (this.busy) return;
      this.selectedId = book.weread_book_id;
      this.preview = null;
      this.previewStale = false;
      this.previewError = "";
      this.librarySearchOpen = false;
      this.libraryQuery = "";
      this.libraryResults = [];
      this.librarySearched = false;
      this.libraryError = "";
      this.actionError = "";
    },
    matchClass(status) {
      if (status === "matched") return "matched";
      if (status === "ambiguous") return "ambiguous";
      return "unmatched";
    },
    matchLabel(match) {
      if (!match) return this.$t("annotations.weread.filterUnmatched");
      if (match.status === "matched") return this.$t("annotations.weread.matchMatched");
      if (match.status === "ambiguous") return this.$t("annotations.weread.matchAmbiguous");
      if (match.reason === "no_epub") return this.$t("annotations.weread.matchNoEpub");
      return this.$t("annotations.weread.matchUnmatched");
    },
    unmatchedReason(reason) {
      return reason === "no_epub"
        ? this.$t("annotations.weread.unmatchedNoEpub")
        : this.$t("annotations.weread.unmatchedNoCandidate");
    },
    chooseCandidate(candidate) {
      if (!candidate || !candidate.has_epub || this.busy) return;
      this.saveMatch(candidate.book_id);
    },
    async saveMatch(bookId) {
      const book = this.selectedBook;
      if (!book) return;
      this.matching = true;
      this.actionError = "";
      this.libraryError = "";
      try {
        const rsp = await this.$backend("/user/weread/match", {
          method: "POST",
          body: JSON.stringify({
            weread_book_id: book.weread_book_id,
            book_id: Number(bookId),
            weread_title: book.title || "",
          }),
        });
        if (rsp.err && rsp.err !== "ok") {
          this.actionError = errorText(this, rsp);
          return;
        }
        book.match = rsp.match;
        this.librarySearchOpen = false;
        this.libraryResults = [];
        this.librarySearched = false;
        this.preview = null;
        this.previewStale = false;
        this.previewError = "";
      } catch (err) {
        this.actionError = errorText(this, { err: "exception", msg: err?.message });
      } finally {
        this.matching = false;
      }
    },
    toggleLibrarySearch() {
      if (this.busy) return;
      this.librarySearchOpen = !this.librarySearchOpen;
      this.libraryError = "";
      this.librarySearched = false;
      this.libraryResults = [];
    },
    async searchLibrary() {
      if (this.busy) return;
      this.librarySearched = true;
      this.librarySearching = true;
      this.libraryError = "";
      try {
        const params = new URLSearchParams();
        params.set("query", (this.libraryQuery || "").trim());
        params.set("limit", "20");
        const rsp = await this.$backend(`/user/weread/library-books?${params.toString()}`);
        if (rsp.err && rsp.err !== "ok") {
          this.libraryError = errorText(this, rsp);
          this.libraryResults = [];
          return;
        }
        this.libraryResults = Array.isArray(rsp.books) ? rsp.books : [];
      } catch (err) {
        this.libraryError = errorText(this, { err: "exception", msg: err?.message });
        this.libraryResults = [];
      } finally {
        this.librarySearching = false;
      }
    },
    async startPreview() {
      const book = this.selectedBook;
      if (!book || !book.match || book.match.status !== "matched" || this.busy) return;
      this.previewLoading = true;
      this.previewError = "";
      this.actionError = "";
      try {
        const rsp = await this.$backend("/user/weread/preview", {
          method: "POST",
          body: JSON.stringify({
            weread_book_id: book.weread_book_id,
            book_id: book.match.book_id,
            on_ambiguous: this.onAmbiguous,
          }),
        });
        if (rsp.err && rsp.err !== "ok") {
          this.previewError = errorText(this, rsp);
          this.preview = null;
          return;
        }
        this.preview = rsp;
        this.previewStale = false;
      } catch (err) {
        this.previewError = errorText(this, { err: "exception", msg: err?.message });
        this.preview = null;
      } finally {
        this.previewLoading = false;
      }
    },
    markPreviewStale() {
      if (this.preview) {
        this.previewStale = true;
      }
    },
    async confirmImport() {
      if (!this.preview || this.previewStale || this.busy) return;
      this.importing = true;
      this.actionError = "";
      try {
        const rsp = await this.$backend("/user/weread/import", {
          method: "POST",
          body: JSON.stringify({ preview_id: this.preview.preview_id }),
        });
        if (rsp.err && rsp.err !== "ok") {
          this.actionError = errorText(this, rsp);
          if (rsp.err === "weread.session_expired" || rsp.err === "weread.nothing_to_import") {
            this.preview = null;
            this.previewError = this.actionError;
          }
          return;
        }
        this.successResult = rsp;
        this.preview = null;
        this.previewStale = false;
        this.$emit("imported", { book_hash: rsp.book_hash, book_id: rsp.book_id });
      } catch (err) {
        this.actionError = errorText(this, { err: "exception", msg: err?.message });
      } finally {
        this.importing = false;
      }
    },
    viewAnnotations() {
      if (this.busy) return;
      const result = this.successResult;
      this.$emit("view", result ? { book_hash: result.book_hash, book_id: result.book_id } : null);
      this.visible = false;
    },
    closeDialog() {
      if (this.busy) return;
      this.visible = false;
    },
    problemReason(item) {
      if (item.status === "no_match") return this.$t("annotations.weread.problemNoMatch");
      if (item.status === "ambiguous") return this.$t("annotations.weread.problemAmbiguous");
      if (item.status === "error") return this.$t("annotations.weread.problemError");
      if (item.degraded === "chapter_start") return this.$t("annotations.weread.problemDegradedChapter");
      if (item.degraded === "chapter_end") return this.$t("annotations.weread.problemDegradedChapter");
      if (item.degraded === "book_start") return this.$t("annotations.weread.problemDegradedBook");
      return this.$t("annotations.weread.problemError");
    },
    formatTime(ms) {
      if (!ms) return "—";
      const date = new Date(ms);
      if (Number.isNaN(date.getTime())) return "—";
      return new Intl.DateTimeFormat(undefined, {
        year: "numeric",
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      }).format(date);
    },
  },
};
</script>

<style scoped>
.weread-dialog-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.weread-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.section-title {
  margin: 0;
  font-size: var(--at-font-md);
  font-weight: 600;
  color: var(--at-text-primary);
}

.conn-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: var(--at-font-xs);
  font-weight: 600;
}

.conn-badge.connected {
  color: color-mix(in srgb, var(--at-color-success) 55%, var(--at-text-primary));
}

.conn-badge.invalid {
  color: var(--at-color-danger);
}

.status-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--at-font-sm);
  color: var(--at-text-secondary);
}

.inline-alert {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-radius: var(--at-radius-sm);
  font-size: var(--at-font-sm);
  line-height: var(--at-line-normal);
}

.inline-alert.error {
  background: color-mix(in srgb, var(--at-color-danger) 10%, var(--at-bg-surface));
  color: color-mix(in srgb, var(--at-color-danger) 65%, var(--at-text-primary));
}

.inline-alert.warning {
  background: color-mix(in srgb, var(--at-color-warning) 12%, var(--at-bg-surface));
  color: var(--at-text-primary);
}

.inline-alert.info {
  background: color-mix(in srgb, var(--at-color-info) 10%, var(--at-bg-surface));
  color: var(--at-text-secondary);
}

.key-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.key-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.helper-link {
  font-size: var(--at-font-sm);
  color: var(--at-color-primary);
  text-decoration: none;
}

.helper-link:hover,
.helper-link:focus-visible {
  text-decoration: underline;
}

.conn-summary {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.conn-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: var(--at-font-sm);
  color: var(--at-text-primary);
}

.conn-label {
  display: inline-block;
  min-width: 84px;
  color: var(--at-text-secondary);
}

.conn-mask {
  padding: 1px 6px;
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-page);
  font-size: var(--at-font-sm);
}

.conn-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.inline-confirm {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border: 1px solid color-mix(in srgb, var(--at-color-danger) 35%, var(--at-border));
  border-radius: var(--at-radius-sm);
  background: color-mix(in srgb, var(--at-color-danger) 6%, var(--at-bg-surface));
}

.confirm-text {
  margin: 0;
  font-size: var(--at-font-sm);
  color: var(--at-text-primary);
  line-height: var(--at-line-normal);
}

.confirm-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.list-stats {
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
}

.empty-hint {
  margin: 0;
  padding: 12px;
  border: 1px dashed var(--at-border);
  border-radius: var(--at-radius-sm);
  color: var(--at-text-secondary);
  font-size: var(--at-font-sm);
  text-align: center;
}

.list-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.search-field {
  flex: 1 1 220px;
  min-width: 180px;
}

.status-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.filter-chip {
  display: inline-flex;
  align-items: center;
  min-height: 40px;
  padding: 4px 10px;
  border: 1px solid var(--at-border);
  border-radius: 999px;
  background: var(--at-bg-surface);
  color: var(--at-text-secondary);
  font-size: var(--at-font-xs);
  cursor: pointer;
}

.filter-chip:hover {
  border-color: var(--at-color-primary);
}

.filter-chip:focus-visible {
  outline: 2px solid var(--at-color-primary);
  outline-offset: 2px;
}

.filter-chip.active {
  border-color: var(--at-color-primary);
  background: color-mix(in srgb, var(--at-color-primary) 10%, var(--at-bg-surface));
  color: var(--at-color-primary);
  font-weight: 600;
}

.filter-hint {
  margin: 0;
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
}

.notebook-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 280px;
  overflow-y: auto;
  padding-right: 2px;
}

.notebook-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
  padding: 8px 10px;
  text-align: left;
  color: inherit;
  background: var(--at-bg-surface);
  border: 1px solid var(--at-border);
  border-radius: var(--at-radius-sm);
  cursor: pointer;
}

.notebook-row:hover {
  border-color: var(--at-color-primary);
}

.notebook-row:focus-visible {
  outline: 2px solid var(--at-color-primary);
  outline-offset: 2px;
}

.notebook-row.selected {
  border-color: var(--at-color-primary);
  background: color-mix(in srgb, var(--at-color-primary) 7%, var(--at-bg-surface));
}

.notebook-cover-wrap {
  flex: 0 0 auto;
  width: 40px;
  height: 56px;
  border-radius: var(--at-radius-sm);
  overflow: hidden;
  background: var(--at-bg-page);
}

.notebook-cover,
.notebook-cover-placeholder {
  width: 100%;
  height: 100%;
}

.notebook-cover-placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--at-text-secondary);
}

.notebook-meta {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.notebook-title-line {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.notebook-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--at-font-sm);
  font-weight: 600;
  color: var(--at-text-primary);
}

.notebook-author,
.notebook-counts,
.notebook-progress {
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.notebook-progress {
  color: var(--at-text-secondary);
}

.match-chip {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: var(--at-font-xs);
  font-weight: 600;
  background: var(--at-bg-page);
  color: var(--at-text-secondary);
}

.match-chip.matched {
  background: color-mix(in srgb, var(--at-color-success) 12%, var(--at-bg-surface));
  color: color-mix(in srgb, var(--at-color-success) 55%, var(--at-text-primary));
}

.match-chip.ambiguous {
  background: color-mix(in srgb, var(--at-color-warning) 14%, var(--at-bg-surface));
  color: var(--at-text-primary);
}

.match-area,
.preview-area {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  border: 1px solid var(--at-border);
  border-radius: var(--at-radius-md);
  background: var(--at-bg-surface);
}

.match-summary {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.match-title {
  margin: 0;
  font-size: var(--at-font-sm);
  font-weight: 600;
  color: var(--at-text-primary);
}

.match-local {
  margin: 4px 0 0;
  font-size: var(--at-font-sm);
  font-weight: 600;
  color: var(--at-text-primary);
}

.match-desc {
  margin: 2px 0 0;
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
  line-height: var(--at-line-normal);
}

.candidate-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.candidate-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 10px;
  width: 100%;
  padding: 8px 10px;
  text-align: left;
  border: 1px solid var(--at-border);
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-surface);
  color: var(--at-text-primary);
  cursor: pointer;
}

.candidate-row:hover:not(:disabled) {
  border-color: var(--at-color-primary);
}

.candidate-row:focus-visible {
  outline: 2px solid var(--at-color-primary);
  outline-offset: 2px;
}

.candidate-row:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.candidate-title {
  font-size: var(--at-font-sm);
  font-weight: 600;
}

.candidate-author,
.candidate-formats {
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
}

.library-search {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-page);
}

.library-search-row {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}

.library-search-row .v-text-field {
  flex: 1 1 180px;
}

.preview-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.preview-title {
  margin: 0;
  font-size: var(--at-font-sm);
  font-weight: 600;
  color: var(--at-text-primary);
}

.preview-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.stat-chip {
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--at-bg-page);
  color: var(--at-text-secondary);
  font-size: var(--at-font-xs);
}

.stat-chip.ok {
  color: color-mix(in srgb, var(--at-color-success) 55%, var(--at-text-primary));
}

.stat-chip.warning {
  color: color-mix(in srgb, var(--at-color-warning) 60%, var(--at-text-primary));
}

.stat-chip.danger {
  color: color-mix(in srgb, var(--at-color-danger) 65%, var(--at-text-primary));
}

.preview-kinds {
  margin: 0;
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
}

.problem-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 180px;
  overflow-y: auto;
}

.problem-title {
  margin: 0;
  font-size: var(--at-font-xs);
  font-weight: 600;
  color: var(--at-text-primary);
}

.problem-row {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 8px;
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-page);
}

.problem-chapter {
  font-size: var(--at-font-xs);
  color: var(--at-text-secondary);
}

.problem-text {
  font-size: var(--at-font-xs);
  color: var(--at-text-primary);
  overflow-wrap: anywhere;
}

.problem-reason {
  font-size: var(--at-font-xs);
  color: color-mix(in srgb, var(--at-color-danger) 65%, var(--at-text-primary));
}

.ambiguous-option {
  padding: 8px 10px;
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-page);
}

.option-label {
  margin: 0 0 4px;
  font-size: var(--at-font-xs);
  font-weight: 600;
  color: var(--at-text-primary);
}

.stale-hint {
  margin: 0;
  font-size: var(--at-font-xs);
  color: color-mix(in srgb, var(--at-color-warning) 60%, var(--at-text-primary));
}

.result-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 8px;
  padding: 24px 12px;
}

.result-icon {
  color: color-mix(in srgb, var(--at-color-success) 55%, var(--at-text-primary));
}

.result-title {
  margin: 0;
  font-size: var(--at-font-lg);
  font-weight: 600;
  color: var(--at-text-primary);
}

.result-summary,
.result-skipped {
  margin: 0;
  font-size: var(--at-font-sm);
  color: var(--at-text-secondary);
  line-height: var(--at-line-normal);
}

.result-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  justify-content: center;
  margin-top: 8px;
}

.list-skeleton {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.skeleton-row {
  display: flex;
  gap: 10px;
  padding: 8px 10px;
  border: 1px solid var(--at-border);
  border-radius: var(--at-radius-sm);
}

.skeleton-cover {
  width: 40px;
  height: 56px;
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-page);
}

.skeleton-lines {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 4px;
}

.skeleton-line {
  height: 12px;
  border-radius: var(--at-radius-sm);
  background: var(--at-bg-page);
}

.skeleton-line.short {
  width: 45%;
}

.load-more-row {
  display: flex;
  justify-content: center;
}

@media (max-width: 600px) {
  .conn-summary {
    flex-direction: column;
  }

  .conn-actions,
  .key-actions {
    width: 100%;
  }

  .conn-actions > .v-btn,
  .key-actions > .v-btn {
    flex: 1 1 auto;
  }

  .notebook-list {
    max-height: 38vh;
  }

  .list-toolbar {
    flex-direction: column;
    align-items: stretch;
  }

  .search-field {
    width: 100%;
  }

  :global(.weread-dialog-card) {
    height: 100vh;
    max-height: 100vh;
    border-radius: 0 !important;
  }
}
</style>
