<template>
  <!-- EPUB合集：库内多选 + 拖动排序 + 合集元数据确认 + 合并入库 -->
  <!-- 风格拼装：选书行=merge_formats_tool.vue，卡片/结果=epub_split.vue，
       combobox=book/_bid/edit.vue，拖拽=index.vue + HomeSectionCard.vue -->
  <v-container fluid class="pa-4">
    <!-- Page header -->
    <v-row class="mb-3" align="center">
      <v-col class="text-center">
        <span class="text-h5 font-weight-bold">{{
          $t("epubMerge.title")
        }}</span>
      </v-col>
      <v-col cols="auto">
        <v-btn size="small" color="error" @click="$router.go(-1)">
          <v-icon size="small" start>mdi-close</v-icon
          >{{ $t("epubMerge.close") }}
        </v-btn>
      </v-col>
    </v-row>

    <v-row justify="center">
      <v-col cols="12" md="10" lg="8">
        <v-card
          rounded="xl"
          variant="outlined"
          class="pa-6"
          style="border: 2px solid #90caf9"
        >
          <v-alert
            type="info"
            density="compact"
            rounded="lg"
            class="mb-5"
            variant="text"
          >
            {{ $t("epubMerge.hint", { max: maxBooks, maxExpanded: maxBooks }) }}
          </v-alert>

          <!-- Search -->
          <v-text-field
            v-model="query"
            :label="$t('epubMerge.searchPlaceholder')"
            :loading="searching"
            variant="outlined"
            density="compact"
            clearable
            hide-details
            class="mb-3"
            prepend-inner-icon="mdi-magnify"
            @keydown.enter.prevent="onEnterSearch"
            @click:clear="clearSearch"
          />
          <div v-if="limitHint" class="text-caption text-error mb-2">
            {{ limitHint }}
          </div>
          <div class="em-book-list mb-4">
            <div v-if="searching" class="text-center py-6">
              <v-progress-circular indeterminate color="primary" size="32" />
            </div>
            <div
              v-else-if="books.length === 0 && searched"
              class="text-center py-4 text-medium-emphasis"
            >
              {{ $t("epubMerge.noResults") }}
            </div>
            <v-list
              v-else-if="books.length > 0"
              density="compact"
              class="pa-0"
              style="background: transparent"
            >
              <v-list-item
                v-for="book in books"
                :key="book.id"
                class="em-book-item"
              >
                <template #prepend
                  ><v-avatar size="44" class="mr-3">
                    <v-img :src="book.thumb" :alt="book.title" cover>
                      <template #error>
                        <v-icon color="grey-lighten-1">mdi-book-outline</v-icon>
                      </template>
                    </v-img>
                  </v-avatar></template
                >

                <v-list-item-title class="em-book-title">{{
                  book.title
                }}</v-list-item-title>
                <v-list-item-subtitle class="em-book-author">{{
                  (book.authors || []).join(", ")
                }}</v-list-item-subtitle>
                <div class="mt-1">
                  <v-chip
                    v-for="file in book.files || []"
                    :key="file.format"
                    size="x-small"
                    :color="file.format === 'EPUB' ? 'primary' : 'default'"
                    variant="outlined"
                    class="mr-1"
                    >{{ file.format }}</v-chip
                  >
                </div>

                <template #append>
                  <v-btn
                    size="x-small"
                    color="primary"
                    :disabled="isSelected(book.id) || !hasEpub(book)"
                    @click="addBook(book)"
                  >
                    <v-icon size="x-small" start>mdi-plus</v-icon
                    >{{ $t("epubMerge.addBtn") }}
                  </v-btn>
                </template>
              </v-list-item>
            </v-list>
          </div>

          <!-- Selected (sortable; 合集默认展开为子书行) -->
          <template v-if="selected.length > 0">
            <div class="mb-1 d-flex justify-space-between align-center">
              <span class="text-subtitle-2 font-weight-bold">
                {{ $t("epubMerge.selectedTitle") }} ({{ flatCount }})
              </span>
              <v-btn
                size="x-small"
                variant="text"
                color="primary"
                @click="clearSelected"
              >
                <v-icon size="x-small" start>mdi-broom</v-icon
                >{{ $t("epubMerge.clearSelection") }}
              </v-btn>
            </div>
            <div class="em-selected-list mb-4">
              <div
                v-for="(unit, index) in selected"
                :key="unit.key"
                draggable="true"
                :class="[
                  'em-selected-item',
                  'em-kind-' + unit.kind,
                  { 'em-drag-over': dragOverKey === unit.key },
                ]"
                @dragstart="onDragStart(unit, $event)"
                @dragover.prevent="onDragOver(unit)"
                @dragleave="onDragLeave(unit)"
                @drop.prevent="onDrop(unit)"
                @dragend="onDragEnd"
              >
                <v-icon
                  class="mr-2 em-drag-handle"
                  :title="$t('epubMerge.orderHint')"
                  >mdi-drag</v-icon
                >
                <span class="em-order-num mr-2">{{ flatPosition(index) }}</span>
                <v-avatar size="36" class="mr-2">
                  <v-img :src="unit.thumb" :alt="unit.title" cover>
                    <template #error>
                      <v-icon color="grey-lighten-1">mdi-book-outline</v-icon>
                    </template>
                  </v-img>
                </v-avatar>
                <div class="em-selected-main">
                  <div v-if="unit.kind === 'group'" class="em-selected-title">
                    {{
                      $t("epubMerge.groupSummary", {
                        title: unit.title,
                        count: unit.partCount,
                      })
                    }}
                  </div>
                  <div v-else class="em-selected-title">
                    {{ unit.title }}
                    <v-icon
                      v-if="
                        unit.kind === 'book' &&
                        (previewPending || previewLoading)
                      "
                      size="x-small"
                      :title="$t('epubMerge.expanding')"
                      >mdi-loading mdi-spin</v-icon
                    >
                  </div>
                  <div v-if="unit.kind === 'part'" class="em-part-sub">
                    {{
                      $t("epubMerge.fromCollection", {
                        title: unit.sourceTitle,
                      })
                    }}
                    ·
                    {{
                      $t("epubMerge.partIndex", {
                        index: unit.partIndex + 1,
                        total: unit.partCount,
                      })
                    }}
                  </div>
                  <div
                    v-else-if="
                      unit.kind === 'group' &&
                      unit.parts.length < unit.partCount
                    "
                    class="em-part-sub"
                  >
                    {{
                      $t("epubMerge.groupPartial", {
                        selected: unit.parts.length,
                        total: unit.partCount,
                      })
                    }}
                  </div>
                </div>
                <v-btn
                  v-if="unit.kind === 'part' && showCollapse(index)"
                  size="x-small"
                  variant="text"
                  color="primary"
                  class="mr-1"
                  :disabled="!canCollapseRun(index)"
                  :title="
                    canCollapseRun(index)
                      ? $t('epubMerge.collapseGroup')
                      : $t('epubMerge.collapseNeedsContiguous')
                  "
                  @click="collapseRun(index)"
                >
                  <v-icon size="x-small" start
                    >mdi-arrow-collapse-vertical</v-icon
                  >{{ $t("epubMerge.collapseGroup") }}
                </v-btn>
                <v-btn
                  v-if="unit.kind === 'group'"
                  size="x-small"
                  variant="text"
                  color="primary"
                  class="mr-1"
                  :title="$t('epubMerge.expandGroup')"
                  @click="expandGroup(index)"
                >
                  <v-icon size="x-small" start>mdi-arrow-expand-vertical</v-icon
                  >{{ $t("epubMerge.expandGroup") }}
                </v-btn>
                <v-btn
                  icon
                  size="x-small"
                  :disabled="index === 0"
                  :title="$t('epubMerge.moveTop')"
                  @click="moveTop(index)"
                  variant="text"
                >
                  <v-icon size="x-small">mdi-chevron-double-up</v-icon>
                </v-btn>
                <v-btn
                  icon
                  size="x-small"
                  :disabled="index === 0"
                  :title="$t('epubMerge.moveUp')"
                  @click="moveUp(index)"
                  variant="text"
                >
                  <v-icon size="x-small">mdi-chevron-up</v-icon>
                </v-btn>
                <v-btn
                  icon
                  size="x-small"
                  :disabled="index === selected.length - 1"
                  :title="$t('epubMerge.moveDown')"
                  @click="moveDown(index)"
                  variant="text"
                >
                  <v-icon size="x-small">mdi-chevron-down</v-icon>
                </v-btn>
                <v-btn
                  icon
                  size="x-small"
                  :disabled="index === selected.length - 1"
                  :title="$t('epubMerge.moveBottom')"
                  @click="moveBottom(index)"
                  variant="text"
                >
                  <v-icon size="x-small">mdi-chevron-double-down</v-icon>
                </v-btn>
                <v-btn
                  icon
                  size="x-small"
                  :title="
                    unit.kind === 'group'
                      ? $t('epubMerge.removeGroup')
                      : $t('epubMerge.remove')
                  "
                  @click="removeBook(index)"
                  variant="text"
                >
                  <v-icon size="x-small">mdi-close</v-icon>
                </v-btn>
              </div>
            </div>
          </template>

          <!-- Preview / config -->
          <template v-if="flatCount >= 2">
            <div v-if="previewLoading" class="text-center py-6">
              <v-progress-circular indeterminate color="primary" size="32" />
              <div class="mt-2 text-medium-emphasis text-caption">
                {{ $t("epubMerge.previewLoading") }}
              </div>
            </div>
            <template v-else-if="preview">
              <v-alert
                v-if="previewErrors.length > 0"
                type="error"
                density="compact"
                rounded="lg"
                class="mb-4"
                variant="text"
              >
                <div v-for="e in previewErrors" :key="e.key">
                  {{ e.label }}：{{ e.msg }}
                </div>
              </v-alert>
              <v-alert
                v-if="allWarnings.length > 0"
                type="warning"
                density="compact"
                rounded="lg"
                class="mb-4"
                variant="text"
              >
                <div v-for="(w, i) in allWarnings" :key="i">{{ w }}</div>
              </v-alert>
              <v-alert
                v-if="preview.expanded_overflow"
                type="error"
                density="compact"
                rounded="lg"
                class="mb-4"
                variant="text"
              >
                {{
                  $t("epubMerge.mergedExpandOverflow", {
                    total: preview.expanded_count,
                    max: preview.max_expanded_books,
                  })
                }}
              </v-alert>

              <v-text-field
                v-model="form.title"
                :label="$t('epubMerge.titleLabel')"
                variant="outlined"
                density="compact"
                maxlength="100"
                counter="100"
                class="mb-1"
                @update:model-value="dirty.title = true"
              />
              <div class="mb-3">
                <div class="text-caption text-medium-emphasis mb-1">
                  {{ $t("epubMerge.authorsLabel") }}
                </div>
                <v-chip
                  v-for="a in form.authors"
                  :key="a"
                  size="small"
                  label
                  class="mr-1 mb-1"
                  >{{ a }}</v-chip
                >
              </div>

              <v-combobox
                v-model="form.isbns"
                :label="$t('epubMerge.isbnsLabel')"
                :hint="$t('epubMerge.isbnsHint')"
                persistent-hint
                hide-selected
                multiple
                variant="outlined"
                density="compact"
                class="mb-1"
                @update:model-value="dirty.isbns = true"
                chips
                item-title="text"
              >
                <template v-slot:chip="{ props, item }">
                  <v-chip v-bind="props" label size="small">
                    {{ item }}
                  </v-chip>
                </template>
              </v-combobox>

              <v-combobox
                v-model="form.tags"
                :items="tagNames"
                :label="$t('epubMerge.tagsLabel')"
                v-model:search="tagInput"
                :loading="tagsLoading"
                :custom-filter="tagFilter"
                hide-selected
                multiple
                variant="outlined"
                density="compact"
                class="mb-1"
                @update:model-value="dirty.tags = true"
                chips
                item-title="text"
              >
                <template v-slot:no-data>
                  <v-list-item v-if="tagInput">
                    <span class="text-body-1 mr-2">{{
                      $t("epubMerge.addNew")
                    }}</span>
                    <v-chip
                      color="green-lighten-3"
                      label
                      size="small"
                      rounded
                      >{{ tagInput }}</v-chip
                    >
                  </v-list-item>
                </template>
                <template v-slot:chip="{ props, item }">
                  <v-chip
                    v-bind="props"
                    color="green-lighten-3"
                    label
                    size="small"
                  >
                    {{ item }}
                  </v-chip>
                </template>
              </v-combobox>

              <v-row density="compact">
                <v-col cols="12" sm="6">
                  <v-combobox
                    v-model="form.publisher"
                    :items="publisherNames"
                    :label="$t('epubMerge.publisherLabel')"
                    v-model:search="publisherInput"
                    :loading="publishersLoading"
                    :custom-filter="tagFilter"
                    clearable
                    hide-no-data
                    variant="outlined"
                    density="compact"
                    @update:model-value="dirty.publisher = true"
                    item-title="text"
                  />
                </v-col>
                <v-col cols="12" sm="6">
                  <v-select
                    v-model="form.language"
                    :items="languageOptions"
                    item-title="name"
                    item-value="code"
                    :label="$t('epubMerge.languageLabel')"
                    :menu-props="{ maxHeight: '300px' }"
                    clearable
                    variant="outlined"
                    density="compact"
                    @update:model-value="dirty.language = true"
                  />
                </v-col>
              </v-row>

              <div class="text-caption text-medium-emphasis mb-1">
                {{ $t("epubMerge.coverLabel") }}
              </div>
              <v-radio-group
                v-model="coverType"
                density="compact"
                class="mt-0 mb-1"
              >
                <v-radio value="first" :label="$t('epubMerge.coverFirst')" />
                <v-radio value="grid" :label="$t('epubMerge.coverGrid')" />
                <v-radio
                  v-for="src in sourceOptions"
                  :key="src.bookId"
                  :value="'book:' + src.bookId"
                >
                  <template v-slot:label>
                    <v-avatar tile size="24" class="mr-2">
                      <img
                        :src="src.thumb"
                        :alt="src.title"
                        loading="lazy"
                        decoding="async"
                      />
                    </v-avatar>
                    <span>{{ src.title }}</span>
                  </template>
                </v-radio>
                <!-- value 带 token：与 coverType 精确匹配才能显示选中态 -->
                <v-radio
                  :value="'upload:' + coverToken"
                  :label="$t('epubMerge.coverUpload')"
                  :disabled="!coverToken"
                />
              </v-radio-group>
              <v-row density="compact" align="center" class="mb-3">
                <v-col cols="12" sm="8">
                  <v-file-input
                    v-model="coverFile"
                    accept="image/jpeg,image/png,image/webp"
                    :label="$t('epubMerge.coverUpload')"
                    variant="outlined"
                    density="compact"
                    hide-details
                    prepend-inner-icon="mdi-image"
                  />
                </v-col>
                <v-col cols="12" sm="4">
                  <v-btn
                    size="small"
                    color="primary"
                    :loading="coverUploading"
                    :disabled="!coverFile"
                    block
                    @click="uploadCover"
                  >
                    {{ $t("epubMerge.coverUploadBtn") }}
                  </v-btn>
                </v-col>
              </v-row>
              <div v-if="coverPreviewUrl" class="mb-3 text-center">
                <img
                  :src="coverPreviewUrl"
                  alt="cover"
                  style="max-height: 160px; border-radius: 8px"
                />
                <div class="text-caption text-medium-emphasis">
                  {{ $t("epubMerge.coverUploaded") }}
                </div>
              </div>

              <v-row density="compact" class="mb-1">
                <v-col cols="12" sm="6">
                  <v-checkbox
                    v-model="form.divider"
                    :label="$t('epubMerge.dividerLabel')"
                    density="compact"
                    hide-details
                  />
                </v-col>
                <v-col cols="12" sm="6">
                  <v-checkbox
                    :model-value="form.deleteSource"
                    :label="$t('epubMerge.deleteSourceLabel')"
                    :disabled="partialSources.length > 0"
                    :hint="
                      partialSources.length > 0
                        ? $t('epubMerge.partialDeleteBlocked')
                        : $t('epubMerge.deleteSourceHint')
                    "
                    persistent-hint
                    @update:model-value="onDeleteSourceChange"
                    density="compact"
                  />
                </v-col>
              </v-row>

              <v-textarea
                v-model="form.description"
                :label="$t('epubMerge.descriptionLabel')"
                variant="outlined"
                density="compact"
                rows="8"
                counter="50000"
                class="mt-2 mb-1"
                @update:model-value="dirty.description = true"
              />
              <v-alert
                v-if="preview && preview.truncated"
                type="warning"
                density="compact"
                rounded="lg"
                class="mb-2"
                variant="text"
              >
                {{ $t("epubMerge.descTruncated") }}
              </v-alert>
              <div class="d-flex justify-end mb-4">
                <v-btn
                  size="x-small"
                  variant="text"
                  color="primary"
                  @click="restoreDescription"
                >
                  <v-icon size="x-small" start>mdi-restore</v-icon
                  >{{ $t("epubMerge.restoreDefault") }}
                </v-btn>
              </div>

              <transition name="em-fade">
                <v-alert
                  v-if="errorMsg"
                  type="error"
                  density="compact"
                  rounded="lg"
                  class="mb-4"
                  variant="text"
                  >{{ errorMsg }}</v-alert
                >
              </transition>

              <div v-if="merging" class="mb-4">
                <div class="mb-1 d-flex justify-space-between text-caption">
                  <span>{{
                    mergeStage ? stageText(mergeStage) : $t("epubMerge.merging")
                  }}</span>
                  <span>{{ progress }}%</span>
                </div>
                <v-progress-linear v-model="progress" height="10" rounded />
                <div class="text-right mt-1">
                  <v-btn
                    size="x-small"
                    variant="text"
                    color="error"
                    :disabled="cancelRequested"
                    @click="cancelMerge"
                    >{{
                      cancelRequested
                        ? $t("epubMerge.cancelRequested")
                        : $t("epubMerge.cancelBtn")
                    }}</v-btn
                  >
                </div>
              </div>

              <v-btn
                block
                size="large"
                color="primary"
                :loading="merging"
                :disabled="!canMerge || merging"
                @click="startMerge"
              >
                <v-icon start>mdi-book-plus-multiple</v-icon>
                {{ $t("epubMerge.mergeBtn") }}
              </v-btn>

              <transition name="em-fade">
                <div v-if="resultBook" class="text-center mt-4">
                  <v-alert
                    type="success"
                    density="compact"
                    rounded="lg"
                    variant="text"
                  >
                    {{ $t("epubMerge.mergeSuccess") }}
                    <a
                      v-if="resultBook.book_id"
                      :href="'/book/' + resultBook.book_id"
                      target="_blank"
                      class="font-weight-bold"
                      >{{ resultBook.title }}</a
                    >
                    <span v-else class="font-weight-bold">{{
                      resultBook.title
                    }}</span>
                  </v-alert>
                </div>
              </transition>
            </template>
            <v-alert
              v-else-if="previewError"
              type="error"
              density="compact"
              rounded="lg"
              class="mb-4"
              variant="text"
              >{{ previewError }}</v-alert
            >
          </template>
          <div
            v-else-if="selected.length > 0"
            class="text-center py-4 text-medium-emphasis text-caption"
          >
            {{ $t("epubMerge.needTwoBooks") }}
          </div>
        </v-card>
      </v-col>
    </v-row>

    <AppDialog
      v-model="deleteSourceDialog"
      :persistent="false"
      type="confirm"
      :title="$t('epubMerge.deleteSourceConfirmTitle')"
      color="deep-orange"
      confirm-dark
      max-width="420px"
      :confirm-text="$t('epubMerge.confirmOk')"
      @confirm="confirmDeleteSource"
      @dismiss="cancelDeleteSource"
    >
      {{ $t("epubMerge.deleteSourceConfirmText") }}
    </AppDialog>
  </v-container>
</template>

<script>
import { languageOptions } from "~/utils/languageCodes";

export default {
  data: () => ({
    query: "",
    books: [],
    searching: false,
    searched: false,
    selected: [],
    // 可选书数上限：默认值与后端 epub_merge_lib.MERGE_MAX_BOOKS 一致，
    // preview 响应会带 max_books 覆盖，改上限只需动后端常量
    maxBooks: 200,
    // 自动展开的显示上限（preview 响应覆盖）：防止一次预览把列表展开出几万行
    previewMaxItems: 800,
    limitHint: "",

    dragKey: null,
    dragOverKey: null,

    preview: null,
    previewLoading: false,
    previewError: "",
    previewSeq: 0,
    previewTimer: null,
    // 选书顺序变化后、新预览返回前为 true：期间禁止合并，避免用旧顺序的
    // 默认标题/简介按新顺序入库（防抖窗口内 previewLoading 仍为 false）
    previewPending: false,

    form: {
      title: "",
      authors: [],
      isbns: [],
      tags: [],
      publisher: "",
      language: "",
      divider: true,
      deleteSource: false,
      description: "",
    },
    dirty: {
      title: false,
      isbns: false,
      tags: false,
      publisher: false,
      language: false,
      description: false,
    },

    tagInput: null,
    tagsList: [],
    tagsLoading: false,
    publisherInput: null,
    publishers: [],
    publishersLoading: false,
    languageOptions,

    coverType: "first",
    coverFile: null,
    coverToken: "",
    coverPreviewUrl: "",
    coverUploading: false,

    merging: false,
    progress: 0,
    mergeStage: "",
    errorMsg: "",
    resultBook: null,
    pollInterval: null,
    cancelRequested: false,
    deleteSourceDialog: false,
  }),
  computed: {
    // 展平后的合并条目数（组按其中子书数计），与输出卷数一致
    flatCount() {
      return this.selected.reduce(
        (n, unit) => n + (unit.kind === "group" ? unit.parts.length : 1),
        0,
      );
    },
    // 封面来源：按唯一源书去重（子书复用合集封面）
    sourceOptions() {
      const seen = new Set();
      const out = [];
      this.selected.forEach((unit) => {
        if (seen.has(unit.bookId)) return;
        seen.add(unit.bookId);
        out.push({
          bookId: unit.bookId,
          title:
            unit.kind === "book" ? unit.title : unit.sourceTitle || unit.title,
          thumb: unit.thumb,
        });
      });
      return out;
    },
    previewErrors() {
      if (!this.preview) return [];
      const out = [];
      (this.preview.books || []).forEach((b) => {
        if (b.error) {
          out.push({
            key: "b" + b.book_id,
            label: b.title || "ID:" + b.book_id,
            msg: b.error,
          });
        }
      });
      (this.preview.items || []).forEach((it) => {
        if (it.error) {
          out.push({
            key: "i" + it.book_id + "@" + it.part,
            label: it.title || it.source_title || "ID:" + it.book_id,
            msg: it.error,
          });
        }
      });
      return out;
    },
    partialSources() {
      return (this.preview && this.preview.partial_sources) || [];
    },
    allWarnings() {
      if (!this.preview) return [];
      const out = [];
      (this.preview.books || []).forEach((b) => {
        (b.warnings || []).forEach((w) => out.push(`${b.title || ""}：${w}`));
      });
      return out;
    },
    tagNames() {
      return this.tagsList.map((t) => t.name);
    },
    publisherNames() {
      return this.publishers.map((p) => p.name);
    },
    canMerge() {
      // authors 为空时服务端兜底「佚名」，前端不再拦截造成无法合并的死局；
      // previewPending 覆盖防抖窗口、previewLoading 覆盖请求窗口，
      // 两者为真时 preview 与当前顺序不一致，禁止提交
      return (
        this.preview &&
        !this.previewPending &&
        !this.previewLoading &&
        this.previewErrors.length === 0 &&
        !this.preview.expanded_overflow &&
        !(this.form.deleteSource && this.partialSources.length > 0) &&
        this.flatCount >= 2 &&
        this.form.title.trim() !== ""
      );
    },
  },
  created() {
    this.$store.commit("navbar", true);
    this.loadCandidates();
  },
  beforeUnmount() {
    if (this.pollInterval) {
      clearInterval(this.pollInterval);
      this.pollInterval = null;
    }
    if (this.previewTimer) {
      clearTimeout(this.previewTimer);
      this.previewTimer = null;
    }
    if (this.coverPreviewUrl) {
      URL.revokeObjectURL(this.coverPreviewUrl);
      this.coverPreviewUrl = "";
    }
  },
  watch: {
    selected: {
      deep: true,
      handler() {
        this.resultBook = null;
        this.errorMsg = "";
        this.limitHint = "";
        // 选书一变立刻作废在途 preview：否则旧响应可能在 250ms 防抖窗口内
        // 返回并清掉 pending，让按钮用旧选择的数据重新可点
        this.previewSeq += 1;
        if (this.previewTimer) {
          clearTimeout(this.previewTimer);
          this.previewTimer = null;
        }
        // 超限也要 preview：preview 返回 expanded_overflow 才能给提示并禁用合并
        if (this.flatCount >= 2) {
          // 拖动排序会连续触发 deep watch，防抖到拖完再请求；
          // 防抖期间即置 pending，合并按钮立刻禁用
          this.previewPending = true;
          this.previewTimer = setTimeout(() => {
            this.previewTimer = null;
            this.loadPreview();
          }, 250);
        } else {
          this.preview = null;
          this.previewPending = false;
          this.previewLoading = false;
        }
      },
    },
  },
  methods: {
    onEnterSearch(e) {
      if (e && e.isComposing) return;
      this.search();
    },
    async search() {
      const q = (this.query || "").trim();
      if (!q) return;
      this.searching = true;
      this.searched = false;
      try {
        const rsp = await this.$backend(
          `/search?title=title:${encodeURIComponent(q)}`,
        );
        this.books = rsp.err === "ok" ? rsp.books || [] : [];
      } catch (_e) {
        this.books = [];
      } finally {
        this.searching = false;
        this.searched = true;
      }
    },
    clearSearch() {
      this.books = [];
      this.searched = false;
    },
    hasEpub(book) {
      return (book.files || []).some((f) => f.format === "EPUB");
    },
    // 显示单元：{kind:'book'} 整本 / {kind:'part'} 合集子书 / {kind:'group'} 收起的组
    itemKey(bookId, part) {
      return part ? `b${bookId}@${part}` : `b${bookId}`;
    },
    isSelected(id) {
      return this.selected.some((unit) => unit.bookId === id);
    },
    addBook(book) {
      if (this.isSelected(book.id) || !this.hasEpub(book)) return;
      if (this.flatCount >= this.maxBooks) {
        // 达上限时给可见反馈（原实现静默 return，用户会以为按钮失灵）
        this.limitHint = this.$t("epubMerge.maxReached", {
          max: this.maxBooks,
        });
        return;
      }
      this.selected.push({
        kind: "book",
        key: this.itemKey(book.id, null),
        bookId: book.id,
        part: null,
        title: book.title,
        thumb: book.thumb,
      });
    },
    // 显示单元 → 有序合并条目（group 展开为其中子书，顺序不变）
    flattenUnits(units) {
      const out = [];
      (units || []).forEach((unit) => {
        if (unit.kind === "group") {
          unit.parts.forEach((part) => {
            out.push({ bookId: part.bookId, part: part.part });
          });
        } else {
          out.push({
            bookId: unit.bookId,
            part: unit.kind === "part" ? unit.part : null,
          });
        }
      });
      return out;
    },
    unitSize(unit) {
      return unit && unit.kind === "group" ? unit.parts.length : 1;
    },
    // 显示行序号 = 展平位置（组按其中子书数占位）
    flatPosition(index) {
      let n = 1;
      for (let i = 0; i < index; i += 1) {
        n += this.unitSize(this.selected[i]);
      }
      return n;
    },
    removeBook(index) {
      this.selected.splice(index, 1);
    },
    clearSelected() {
      this.selected = [];
      this.resetForm();
    },
    resetForm() {
      this.preview = null;
      this.previewError = "";
      this.previewPending = false;
      this.cancelRequested = false;
      this.deleteSourceDialog = false;
      this.form = {
        title: "",
        authors: [],
        isbns: [],
        tags: [],
        publisher: "",
        language: "",
        divider: true,
        deleteSource: false,
        description: "",
      };
      this.dirty = {
        title: false,
        isbns: false,
        tags: false,
        publisher: false,
        language: false,
        description: false,
      };
    },
    // 拖拽排序（抄首页 index.vue 模式：dragKey/dragOverKey + splice）
    onDragStart(unit, event) {
      this.dragKey = unit.key;
      if (event && event.dataTransfer) {
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("text/plain", unit.key);
      }
    },
    onDragOver(unit) {
      if (this.dragKey && this.dragKey !== unit.key) {
        this.dragOverKey = unit.key;
      }
    },
    onDragLeave(unit) {
      if (this.dragOverKey === unit.key) {
        this.dragOverKey = null;
      }
    },
    onDrop(unit) {
      const from = this.selected.findIndex((u) => u.key === this.dragKey);
      const to = this.selected.findIndex((u) => u.key === unit.key);
      if (from === -1 || to === -1 || from === to) {
        this.onDragEnd();
        return;
      }
      const order = this.selected.slice();
      const [moved] = order.splice(from, 1);
      order.splice(to, 0, moved);
      this.selected = order;
      this.onDragEnd();
    },
    onDragEnd() {
      this.dragKey = null;
      this.dragOverKey = null;
    },
    // 同一合集的连续 part 段（收起按钮只作用于整段连续子书）
    runBounds(index) {
      const unit = this.selected[index];
      if (!unit || unit.kind !== "part") return null;
      let start = index;
      while (start > 0) {
        const prev = this.selected[start - 1];
        if (prev.kind !== "part" || prev.bookId !== unit.bookId) break;
        start -= 1;
      }
      let end = index;
      while (end < this.selected.length - 1) {
        const next = this.selected[end + 1];
        if (next.kind !== "part" || next.bookId !== unit.bookId) break;
        end += 1;
      }
      return { start, end };
    },
    showCollapse(index) {
      const bounds = this.runBounds(index);
      return (
        !!bounds && bounds.start === index && bounds.end - bounds.start + 1 >= 2
      );
    },
    // 该合集当前已选子书总数（含被其它书隔开的段/已收起的组）
    sameBookPartCount(bookId) {
      return this.selected.reduce((n, unit) => {
        if (unit.bookId !== bookId) return n;
        if (unit.kind === "part") return n + 1;
        if (unit.kind === "group") return n + unit.parts.length;
        return n;
      }, 0);
    },
    // 只有全部子书连续排列时才允许收起；被其它书隔开时置灰
    canCollapseRun(index) {
      const bounds = this.runBounds(index);
      if (!bounds) return false;
      const runLen = bounds.end - bounds.start + 1;
      if (runLen < 2) return false;
      return runLen === this.sameBookPartCount(this.selected[index].bookId);
    },
    collapseRun(index) {
      if (!this.canCollapseRun(index)) return;
      const bounds = this.runBounds(index);
      const run = this.selected.slice(bounds.start, bounds.end + 1);
      const first = run[0];
      const group = {
        kind: "group",
        key: `g${first.bookId}`,
        bookId: first.bookId,
        title: first.sourceTitle || first.title,
        thumb: first.thumb,
        partCount: first.partCount,
        parts: run,
      };
      const next = this.selected.slice();
      next.splice(bounds.start, run.length, group);
      this.selected = next;
    },
    expandGroup(index) {
      const unit = this.selected[index];
      if (!unit || unit.kind !== "group") return;
      const next = this.selected.slice();
      next.splice(index, 1, ...unit.parts);
      this.selected = next;
    },
    moveUp(index) {
      if (index <= 0) return;
      const order = this.selected.slice();
      [order[index - 1], order[index]] = [order[index], order[index - 1]];
      this.selected = order;
    },
    moveDown(index) {
      if (index >= this.selected.length - 1) return;
      const order = this.selected.slice();
      [order[index + 1], order[index]] = [order[index], order[index + 1]];
      this.selected = order;
    },
    moveTop(index) {
      const order = this.selected.slice();
      const [moved] = order.splice(index, 1);
      order.unshift(moved);
      this.selected = order;
    },
    moveBottom(index) {
      const order = this.selected.slice();
      const [moved] = order.splice(index, 1);
      order.push(moved);
      this.selected = order;
    },
    async loadCandidates() {
      this.tagsLoading = true;
      this.publishersLoading = true;
      try {
        const [tagRsp, pubRsp] = await Promise.all([
          this.$backend("/tag"),
          this.$backend("/publisher"),
        ]);
        if (tagRsp && tagRsp.items) this.tagsList = tagRsp.items.slice(0, 100);
        if (pubRsp && pubRsp.items)
          this.publishers = pubRsp.items.slice(0, 100);
      } catch (_e) {
        // ignore
      } finally {
        this.tagsLoading = false;
        this.publishersLoading = false;
      }
    },
    tagFilter(item, queryText) {
      return item.toLowerCase().includes(queryText.toLowerCase());
    },
    // 默认展开：preview 返回后把整本合集单元原位替换为子书单元。
    // 幂等：列表里已无该书的整本单元时不再动作；group 是用户显式收起，不展开。
    expandMergedUnits(data) {
      const byId = {};
      (data.books || []).forEach((book) => {
        byId[book.book_id] = book;
      });
      const partBookIds = new Set();
      this.selected.forEach((unit) => {
        if (unit.kind !== "book") partBookIds.add(unit.bookId);
      });
      const next = [];
      let changed = false;
      let flat = 0;
      // 后缀最小占用：后面每个单元至少占的行数（组按其子书数，其它 1）
      const suffix = new Array(this.selected.length + 1).fill(0);
      for (let i = this.selected.length - 1; i >= 0; i -= 1) {
        const unit = this.selected[i];
        const minSize = unit.kind === "group" ? unit.parts.length : 1;
        suffix[i] = suffix[i + 1] + minSize;
      }
      this.selected.forEach((unit, index) => {
        if (unit.kind !== "book" || partBookIds.has(unit.bookId)) {
          next.push(unit);
          flat += this.unitSize(unit);
          return;
        }
        const source = byId[unit.bookId];
        const leaves = (source && source.merged && source.merged.books) || [];
        if (leaves.length < 2) {
          next.push(unit);
          flat += 1;
          return;
        }
        // 显示上限内才展开；并为后续单元预留最小行数，保证下一轮
        // preview 的条目数也不超过上限（否则请求会被后端拒绝）。
        // 放不下的合集保留整本项——合并时仍按整本展开，输出卷数不变。
        if (flat + leaves.length + suffix[index + 1] > this.previewMaxItems) {
          next.push(unit);
          flat += 1;
          return;
        }
        changed = true;
        flat += leaves.length;
        leaves.forEach((leaf, idx) => {
          next.push({
            kind: "part",
            key: this.itemKey(unit.bookId, leaf.prefix),
            bookId: unit.bookId,
            part: leaf.prefix,
            partIndex: idx,
            partCount: leaves.length,
            title: leaf.title || "",
            sourceTitle: source.title || unit.title,
            thumb: unit.thumb,
          });
        });
      });
      if (changed) this.selected = next;
      return changed;
    },
    applyPreview(data) {
      this.preview = data;
      if (data.max_books) this.maxBooks = data.max_books;
      if (data.max_preview_items) this.previewMaxItems = data.max_preview_items;
      if (!this.dirty.title) this.form.title = data.default_title || "";
      this.form.authors = data.authors_union || [];
      if (!this.dirty.isbns) this.form.isbns = data.isbns_union || [];
      if (!this.dirty.tags) this.form.tags = data.tags_union || [];
      if (!this.dirty.publisher)
        this.form.publisher = data.publisher_default || "";
      if (!this.dirty.language)
        this.form.language = data.language_default || "";
      if (!this.dirty.description)
        this.form.description = data.description_default || "";
      if (this.coverType.startsWith("book:")) {
        const id = parseInt(this.coverType.split(":")[1], 10);
        if (!this.isSelected(id)) this.coverType = "first";
      }
      // 部分保留时「合并后删除源书」不可用：已勾选的自动关掉（提示见开关下方）
      if (this.partialSources.length > 0 && this.form.deleteSource) {
        this.form.deleteSource = false;
      }
      if (!Array.isArray(data.items)) return false;
      return this.expandMergedUnits(data);
    },
    async loadPreview() {
      // 递增序号丢弃过期响应：快速连续操作时后到的旧数据不得覆盖新数据
      const seq = ++this.previewSeq;
      this.previewLoading = true;
      this.previewError = "";
      let expanded = false;
      try {
        const items = this.flattenUnits(this.selected).map((it) => ({
          book_id: it.bookId,
          part: it.part,
        }));
        const rsp = await this.$backend("/toolbox/epub_merge/preview", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ items }),
        });
        if (seq !== this.previewSeq) return;
        if (rsp.err === "ok") {
          expanded = this.applyPreview(rsp.data);
        } else {
          this.preview = null;
          this.previewError = rsp.msg || rsp.err;
        }
      } catch (e) {
        if (seq !== this.previewSeq) return;
        this.preview = null;
        this.previewError = String(e);
      } finally {
        if (seq === this.previewSeq) {
          this.previewLoading = false;
          // 展开产生了新的 selected → watcher 会重新 preview；
          // 两轮之间保持 pending，禁止用旧预览的默认值提交
          this.previewPending = !!expanded;
        }
      }
    },
    stageText(stage) {
      const map = {
        starting: this.$t("epubMerge.stageStarting"),
        loading: this.$t("epubMerge.stageLoading"),
        cover: this.$t("epubMerge.stageCover"),
        merging: this.$t("epubMerge.stageMerging"),
        validating: this.$t("epubMerge.stageValidating"),
        saving: this.$t("epubMerge.stageSaving"),
      };
      return map[stage] || this.$t("epubMerge.merging");
    },
    restoreDescription() {
      if (this.preview) {
        this.form.description = this.preview.description_default || "";
        this.dirty.description = false;
      }
    },
    onDeleteSourceChange(value) {
      // 破坏性操作走确认弹窗；取消则不改变选择
      if (value) {
        this.deleteSourceDialog = true;
      } else {
        this.form.deleteSource = false;
      }
    },
    confirmDeleteSource() {
      // 确认弹窗打开期间可能因删除子书变成「部分保留」，此时不得再删源
      if (this.partialSources.length > 0) {
        this.form.deleteSource = false;
        this.deleteSourceDialog = false;
        this.errorMsg = this.$t("epubMerge.partialDeleteBlocked");
        return;
      }
      this.form.deleteSource = true;
      this.deleteSourceDialog = false;
    },
    cancelDeleteSource() {
      this.form.deleteSource = false;
    },
    async cancelMerge() {
      this.cancelRequested = true;
      try {
        const rsp = await this.$backend("/toolbox/epub_merge/cancel", {
          method: "POST",
        });
        if (rsp.err !== "ok") this.errorMsg = rsp.msg || rsp.err;
      } catch (e) {
        this.errorMsg = String(e);
      }
    },
    async uploadCover() {
      if (!this.coverFile) return;
      this.coverUploading = true;
      try {
        const formData = new FormData();
        formData.append("file", this.coverFile);
        const response = await fetch("/api/toolbox/epub_merge/cover_upload", {
          method: "POST",
          body: formData,
        });
        const rsp = await response.json();
        if (rsp.err === "ok") {
          this.coverToken = rsp.data.token;
          this.coverType = `upload:${rsp.data.token}`;
          if (this.coverPreviewUrl) URL.revokeObjectURL(this.coverPreviewUrl);
          this.coverPreviewUrl = URL.createObjectURL(this.coverFile);
        } else {
          this.errorMsg = rsp.msg || rsp.err;
        }
      } catch (e) {
        this.errorMsg = String(e);
      } finally {
        this.coverUploading = false;
      }
    },
    async startMerge() {
      if (!this.canMerge) return;
      this.errorMsg = "";
      this.resultBook = null;
      this.merging = true;
      this.progress = 0;
      this.mergeStage = "";
      this.cancelRequested = false;
      let cover = { type: "first" };
      if (this.coverType.startsWith("upload:")) {
        cover = { type: this.coverType };
      } else if (this.coverType.startsWith("book:")) {
        cover = { type: this.coverType };
      } else if (this.coverType === "grid") {
        cover = { type: "grid" };
      }
      try {
        const items = this.flattenUnits(this.selected).map((it) => ({
          book_id: it.bookId,
          part: it.part,
        }));
        const rsp = await this.$backend("/toolbox/epub_merge/merge", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            items,
            title: this.form.title.trim(),
            authors: this.form.authors,
            description: this.form.description,
            isbns: this.form.isbns,
            tags: this.form.tags,
            publisher: this.form.publisher,
            language: this.form.language,
            divider: this.form.divider,
            delete_source: this.form.deleteSource,
            cover,
          }),
        });
        if (rsp.err === "ok") {
          this.pollProgress();
        } else {
          this.errorMsg = rsp.msg || rsp.err;
          this.merging = false;
        }
      } catch (e) {
        this.errorMsg = String(e);
        this.merging = false;
      }
    },
    pollProgress() {
      if (this.pollInterval) clearInterval(this.pollInterval);
      this.pollInterval = setInterval(async () => {
        try {
          const rsp = await this.$backend("/toolbox/epub_merge/progress");
          if (rsp.err === "ok" && rsp.data) {
            this.progress = rsp.data.progress || 0;
            this.mergeStage = rsp.data.stage || "";
            if (rsp.data.status === "completed") {
              clearInterval(this.pollInterval);
              this.pollInterval = null;
              this.merging = false;
              this.progress = 100;
              this.resultBook = rsp.data.new_book_id
                ? { book_id: rsp.data.new_book_id, title: this.form.title }
                : { book_id: "", title: this.form.title };
            }
          } else {
            clearInterval(this.pollInterval);
            this.pollInterval = null;
            this.merging = false;
            this.errorMsg = (rsp && (rsp.msg || rsp.err)) || "failed";
          }
        } catch (e) {
          clearInterval(this.pollInterval);
          this.pollInterval = null;
          this.merging = false;
          this.errorMsg = String(e);
        }
      }, 2000);
    },
  },
};
</script>

<style scoped>
.em-book-list {
  max-height: 260px;
  overflow-y: auto;
}

.em-book-item {
  border-radius: 8px !important;
  margin-bottom: 4px;
}

.em-book-title {
  font-size: 13px !important;
  white-space: normal !important;
  line-height: 1.3;
}

.em-book-author {
  font-size: 11px !important;
}

.em-selected-list {
  max-height: 320px;
  overflow-y: auto;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 8px;
  padding: 4px;
}

.em-selected-item {
  display: flex;
  align-items: center;
  border-radius: 8px;
  padding: 6px 4px;
  transition:
    background 0.15s,
    border 0.15s;
  border: 1px solid transparent;
}

.em-selected-item:hover {
  background: rgba(144, 202, 249, 0.15);
}

.em-drag-over {
  background: rgba(144, 202, 249, 0.3) !important;
  border: 1px dashed #42a5f5;
}

.em-drag-handle {
  cursor: grab;
}

.em-order-num {
  min-width: 20px;
  text-align: center;
  font-weight: bold;
  color: #42a5f5;
}

.em-selected-title {
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.em-selected-main {
  flex: 1 1 auto;
  min-width: 0;
}

/* 子书行缩进 + 左边框，收起组用背景色区分 */
.em-kind-part {
  margin-left: 20px;
  border-left: 2px solid #90caf9;
  padding-left: 8px;
}

.em-kind-group {
  background: rgba(144, 202, 249, 0.12);
  border: 1px solid rgba(66, 165, 245, 0.35);
}

.em-part-sub {
  font-size: 11px;
  color: rgba(0, 0, 0, 0.54);
  line-height: 1.3;
  margin-top: 1px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.em-fade-enter-active,
.em-fade-leave-active {
  transition:
    opacity 0.3s,
    transform 0.25s;
}
.em-fade-enter,
.em-fade-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}
</style>
