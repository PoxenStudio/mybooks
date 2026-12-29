<template>
  <v-card class="admin-books-page">
    <v-card-title> {{ $t("admin.books.title") }}</v-card-title>
    <v-card-text> {{ $t("admin.books.description") }} </v-card-text>
    <v-card-actions class="pa-4">
      <!-- 第一行：主要操作按钮 -->
      <v-row no-gutters>
        <v-col cols="12" class="d-flex flex-wrap ga-2 mb-2">
          <v-btn
            :disabled="loading"
            color="primary"
            @click="getDataFromApi"
            class="flex-shrink-0"
            :icon="$vuetify.display.xs"
            :size="$vuetify.display.xs ? 'small' : undefined"
          >
            <v-icon>mdi-reload</v-icon>
            <span v-if="!$vuetify.display.xs">{{ $t("admin.books.refresh") }}</span>
          </v-btn>
          <v-menu>
            <template v-slot:activator="{ props }">
              <v-btn
                :disabled="loading || scraping"
                color="green"
                class="flex-shrink-0 text-white"
                :icon="$vuetify.display.xs"
                :size="$vuetify.display.xs ? 'small' : undefined"
                v-bind="props"
              >
                <v-icon>mdi-dots-vertical</v-icon>
                <span v-if="!$vuetify.display.xs">{{ $t("admin.books.batchProcess") }}</span>
              </v-btn>
            </template>
            <v-list>
              <v-list-item @click="showClearRareTagsDialog">
                <template #prepend>
                  <v-icon>mdi-tag-remove-outline</v-icon>
                </template>
                <v-list-item-title>{{ $t("admin.books.clearRareTags") }}</v-list-item-title>
              </v-list-item>
              <v-list-item @click="showEpubConvertDialog">
                <template #prepend>
                  <v-icon>mdi-transfer</v-icon>
                </template>
                <v-list-item-title>{{ $t("admin.books.epubConvert") }}</v-list-item-title>
              </v-list-item>
              <v-list-item @click="saveMetaToFiles" :disabled="books_selected.length === 0">
                <template #prepend>
                  <v-icon>mdi-file-sync</v-icon>
                </template>
                <v-list-item-title>{{ $t("admin.books.saveMetaToFile") }}</v-list-item-title>
              </v-list-item>
              <v-list-item @click="showUpdateTitleSortDialog">
                <template #prepend>
                  <v-icon>mdi-sort-alphabetical-ascending</v-icon>
                </template>
                <v-list-item-title>{{ $t("admin.books.updateTitleSort") }}</v-list-item-title>
              </v-list-item>
              <v-list-item @click="showExtractCatalogDialog">
                <template #prepend>
                  <v-icon>mdi-format-list-bulleted</v-icon>
                </template>
                <v-list-item-title>{{ $t("admin.books.extractCatalog") }}</v-list-item-title>
              </v-list-item>
              <v-list-item @click="showExtractWordCountDialog">
                <template #prepend>
                  <word-count-icon />
                </template>
                <v-list-item-title>{{ $t("admin.books.extractWordCount") }}</v-list-item-title>
              </v-list-item>
              <v-list-item v-if="aiModuleOn" @click="aiFill" :disabled="books_selected.length === 0">
                <template #prepend>
                  <v-icon>mdi-robot</v-icon>
                </template>
                <v-list-item-title>{{ $t("admin.books.aiUpdate") }}</v-list-item-title>
              </v-list-item>
              <v-list-item v-if="allowFolder" @click="showFolderBatchDialog" :disabled="books_selected.length === 0">
                <template #prepend>
                  <v-icon>mdi-folder-outline</v-icon>
                </template>
                <v-list-item-title>{{ $t("folder.batchSet") }}</v-list-item-title>
              </v-list-item>
              <v-list-item
                v-if="sharedReadingModuleOn"
                @click="showBooklistBatchDialog"
                :disabled="books_selected.length === 0"
              >
                <template #prepend>
                  <v-icon>mdi-playlist-plus</v-icon>
                </template>
                <v-list-item-title>{{ $t("admin.books.addToBooklist") }}</v-list-item-title>
              </v-list-item>
              <v-list-item
                v-if="physicalModuleOn"
                @click="showExchangeTypeDialog"
                :disabled="books_selected.length === 0"
              >
                <template #prepend>
                  <v-icon>mdi-swap-horizontal</v-icon>
                </template>
                <v-list-item-title>{{ $t("admin.books.exchangeType") }}</v-list-item-title>
              </v-list-item>
              <v-list-item @click="showClearInvalidItemsDialog">
                <template #prepend>
                  <v-icon>mdi-database-remove-outline</v-icon>
                </template>
                <v-list-item-title>{{ $t("admin.books.clearInvalidItems") }}</v-list-item-title>
              </v-list-item>
              <v-list-item @click="updateAllMeta">
                <template #prepend>
                  <v-icon>mdi-book-refresh-outline</v-icon>
                </template>
                <v-list-item-title>{{ $t("admin.books.updateAllMeta") }}</v-list-item-title>
              </v-list-item>
              <v-list-item :disabled="!use_dynamic_cover" @click="updateWithDynamicCover">
                <template #prepend>
                  <v-icon>mdi-image-refresh-outline</v-icon>
                </template>
                <v-list-item-title>{{ $t("admin.books.updateAllDynamicCover") }}</v-list-item-title>
              </v-list-item>
              <v-list-item :disabled="!use_dynamic_cover" @click="resetDynamicCover">
                <template #prepend>
                  <v-icon>mdi-image-refresh-outline</v-icon>
                </template>
                <v-list-item-title>{{ $t("admin.books.resetAllDynamicCover") }}</v-list-item-title>
              </v-list-item>
            </v-list>
          </v-menu>
          <v-btn
            :disabled="loading || scraping"
            color="secondary"
            @click="showDialogAutoFile"
            class="flex-shrink-0"
            :icon="$vuetify.display.xs"
            :size="$vuetify.display.xs ? 'small' : undefined"
          >
            <v-icon>mdi-book-refresh-outline</v-icon>
            <span v-if="!$vuetify.display.xs">{{
              $t(books_selected.length > 0 ? "admin.books.autoUpdateSelected" : "admin.books.autoUpdate")
            }}</span>
          </v-btn>
          <v-btn
            v-if="!loading && books_selected.length > 0"
            color="error"
            @click="showDeleteSelectedBooksDialog"
            class="flex-shrink-0 text-white"
            :icon="$vuetify.display.xs"
            :size="$vuetify.display.xs ? 'small' : undefined"
          >
            <v-icon>mdi-delete</v-icon>
            <span v-if="!$vuetify.display.xs">{{ $t("admin.books.deleteSelected") }}</span>
          </v-btn>
          <v-btn
            v-if="anyTaskRunning"
            color="orange-darken-4"
            @click="cancel_dialog = true"
            class="flex-shrink-0 text-white"
            :icon="$vuetify.display.xs"
            :size="$vuetify.display.xs ? 'small' : undefined"
          >
            <v-icon>mdi-stop-circle-outline</v-icon>
            <span v-if="!$vuetify.display.xs">{{ $t("admin.books.cancelTask") }}</span>
          </v-btn>
          <v-select
            v-if="allowPhysicalBooks"
            density="compact"
            v-model="book_type_filter"
            :items="[
              { text: $t('admin.books.allBooks'), value: -1 },
              { text: $t('admin.books.bookEBook'), value: 0 },
              { text: $t('admin.books.bookPhysical'), value: 1 },
            ]"
            :label="$t('admin.books.bookTypeFilter')"
            variant="outlined"
            hide-details
            class="flex-shrink-0"
            style="max-width: 150px; min-width: 100px"
            item-title="text"
          ></v-select>
          <search-bar
            v-model="search"
            :categories="searchCategories"
            :default-category="searchCategory"
            :search-fn="doSearch"
            :label="$t('admin.books.search')"
            style="min-width: 220px"
          />
        </v-col>
      </v-row>
    </v-card-actions>
    <v-progress-linear
      v-if="scraping && progress.count_total > 0"
      :value="progressPercent"
      height="24"
      color="green"
      background-color="green"
      style="opacity: 1"
      class="mb-4"
    >
      <strong class="text-white"
        >{{ $t("admin.books.scraping") }} {{ progress.count_processed }} / {{ progress.count_total }} ({{
          $t("admin.books.failed")
        }}: {{ progress.count_failed }}, {{ $t("admin.books.skipped") }}: {{ progress.count_skipped }}) ({{
          progressPercent
        }}%)</strong
      >
    </v-progress-linear>
    <v-progress-linear
      v-if="ai_scraping && ai_progress.count_total > 0"
      :value="aiProgressPercent"
      height="24"
      color="green"
      background-color="green"
      style="opacity: 1"
      class="mb-4"
    >
      <strong class="text-white"
        >{{ $t("admin.books.aiUpdate") }} {{ ai_progress.count_processed }} / {{ ai_progress.count_total }} ({{
          $t("admin.books.failed")
        }}: {{ ai_progress.count_failed }}, {{ $t("admin.books.skipped") }}: {{ ai_progress.count_skipped }}) ({{
          aiProgressPercent
        }}%)</strong
      >
    </v-progress-linear>
    <v-data-table-server
      density="compact"
      class="text-body-2 admin-books-table"
      show-select
      v-model="books_selected"
      item-value="id"
      :search="search"
      :headers="responsiveHeaders"
      :items="items"
      v-model:page="options.page"
      v-model:items-per-page="options.itemsPerPage"
      v-model:sort-by="options.sortBy"
      :items-length="total"
      :loading="loading"
      :items-per-page-options="[10, 50, 100, 200, 500, 1000]"
      :mobile-breakpoint="600"
    >
      <template v-slot:top>
        <div class="admin-books-top-bar">
          <div class="d-flex align-center" style="gap: 4px">
            <v-text-field
              v-model.number="jumpPage"
              type="number"
              :min="1"
              :max="totalPages"
              density="compact"
              hide-details
              variant="underlined"
              class="page-jump-input"
              @keyup.enter="goToPage"
              @blur="goToPage"
            ></v-text-field>
            <span class="text-body-2">/ {{ totalPages }}</span>
          </div>
          <div class="admin-books-top-bar__per-page">
            <span class="text-body-2">{{ $vuetify.locale.t("$vuetify.dataFooter.itemsPerPageText") }}</span>
            <v-select
              :model-value="options.itemsPerPage"
              @update:model-value="setItemsPerPage"
              :items="[10, 50, 100, 200, 500, 1000]"
              density="compact"
              hide-details
              variant="underlined"
              :aria-label="$vuetify.locale.t('$vuetify.dataFooter.itemsPerPageText')"
              class="admin-books-top-items-per-page"
            ></v-select>
          </div>
        </div>
      </template>
      <template v-slot:item.status="{ item }">
        <v-chip size="small" v-if="item.status == 'ready'" color="success">{{ $t("admin.books.status.ready") }}</v-chip>
        <v-chip size="small" v-else-if="item.status == 'exist'" color="grey-lighten-3">{{
          $t("admin.books.status.exist")
        }}</v-chip>
        <v-chip size="small" v-else-if="item.status == 'imported'" color="primary">{{
          $t("admin.books.status.imported")
        }}</v-chip>
        <v-chip size="small" v-else-if="item.status == 'new'" color="grey">{{ $t("admin.books.status.new") }}</v-chip>
        <v-chip size="small" v-else color="info">{{ item.status }}</v-chip>
      </template>
      <template v-slot:item.img="{ item }">
        <a target="_blank" :href="item.img">
          <v-img :src="item.thumb" :aspect-ratio="3 / 4" cover />
        </a>
      </template>
      <template v-slot:item.id="{ item }">
        <a target="_blank" :href="`/book/${item.id}`">{{ item.id }}</a>
      </template>
      <template v-slot:item.book_type="{ item }">
        <v-chip size="small" :color="item.book_type === 1 ? 'success' : 'primary'">
          {{ item.book_type === 1 ? $t("admin.books.bookPhysical") : $t("admin.books.bookEBook") }}
        </v-chip>
      </template>
      <template v-slot:item.book_count="{ item }">
        <span v-if="item.book_type === 1" v-bind="editTrigger(item, 'book_count')">{{ item.book_count || 0 }}</span>
        <span v-else>-</span>
      </template>
      <template v-slot:item.title="{ item }">
        <span v-bind="editTrigger(item, 'title')">
          <span class="three-lines" style="max-width: 200px; min-width: 120px">{{ item.title }}</span>
        </span>
      </template>

      <template v-slot:item.author="{ item }">
        <span v-bind="editTrigger(item, 'authors')">
          <span class="three-lines" style="max-width: 200px" v-if="item.authors">{{ item.authors.join("/") }}</span>
          <span v-else> - </span>
        </span>
      </template>

      <template v-slot:item.rating="{ item }">
        <span v-bind="editTrigger(item, 'rating')">
          <span v-if="item.rating">{{ toStars(item.rating) }} {{ $t("admin.books.ratingStarSuffix") }}</span>
          <span v-else> - </span>
        </span>
      </template>

      <template v-slot:item.category="{ item }">
        <span v-bind="editTrigger(item, 'category')">
          <span v-if="item.category != null">{{ item.category || "-" }}</span>
          <span v-else> - </span>
        </span>
      </template>

      <template v-slot:item.folder="{ item }">
        <span v-bind="editTrigger(item, 'folder')">
          <span v-if="item.folder != null">{{ item.folder || "-" }}</span>
          <span v-else> - </span>
        </span>
      </template>

      <template v-slot:item.language="{ item }">
        <span v-bind="editTrigger(item, 'languages')">
          <span v-if="item.languages != null">{{
            languageOptions.find((l) => l.code === item.languages)?.name || item.languages
          }}</span>
          <span v-else> - </span>
        </span>
      </template>

      <template v-slot:item.series="{ item }">
        <span v-bind="editTrigger(item, 'series')">
          <span v-if="item.series != null" class="three-lines" style="max-width: 110px; min-width: 60px">{{
            item.series
          }}</span>
          <span v-else> - </span>
        </span>
      </template>

      <template v-slot:item.publisher="{ item }">
        <span v-bind="editTrigger(item, 'publisher')">
          <span v-if="item.publisher != null" class="three-lines" style="max-width: 110px; min-width: 60px">{{
            item.publisher
          }}</span>
          <span v-else> - </span>
        </span>
      </template>

      <template v-slot:item.tags="{ item }">
        <span v-bind="editTrigger(item, 'tags')">
          <span style="width: 200px" class="three-lines" v-if="item.tags">{{ item.tags.join("/") }}</span>
          <span v-else> - </span>
        </span>
      </template>

      <template v-slot:item.comments="{ item }">
        <span v-bind="editTrigger(item, 'comments')">
          <span :title="item.comments" style="width: 300px" class="three-lines">{{ item.comments.substr(0, 80) }}</span>
        </span>
      </template>

      <template v-slot:item.actions="{ item }">
        <v-btn
          color="error"
          class="text-white"
          :size="!$vuetify.display.xs ? 'small' : undefined"
          @click="showDeleteBookDialog(item)"
        >
          <v-icon :size="!$vuetify.display.xs ? 'small' : undefined">mdi-delete</v-icon>
          <span>{{ $t("admin.books.deleteBook") }}</span>
        </v-btn>
      </template>
      <template v-slot:footer.prepend>
        <span
          v-if="books_selected.length > 0 && !$vuetify.display.xs"
          class="text-caption text-medium-emphasis mx-2"
        >
          {{
            $t("admin.books.selectedCount", {
              count: books_selected.length,
            })
          }}
        </span>
        <div class="d-flex align-center" style="gap: 4px">
          <v-text-field
            v-model.number="jumpPage"
            type="number"
            :min="1"
            :max="totalPages"
            density="compact"
            hide-details
            variant="underlined"
            class="page-jump-input"
            @keyup.enter="goToPage"
            @blur="goToPage"
          ></v-text-field>
          <span class="text-body-2">/ {{ totalPages }}</span>
        </div>
      </template>
    </v-data-table-server>

    <!-- 小浮窗提醒 -->
    <v-snackbar v-model="snack" :timeout="3000" :color="snackColor" location="top">
      {{ snackText }}

      <template v-slot:actions="{ props }">
        <v-btn v-bind="props" variant="text" @click="snack = false">
          {{ $t("admin.books.close") }}
        </v-btn>
      </template>
    </v-snackbar>

    <AppDialog
      v-model="edit_dialog"
      type="action"
      :title="editTitle"
      :max-width="600"
      :confirm-text="$t('admin.books.save')"
      :dismiss-label="$t('admin.books.cancel')"
      @confirm="confirmEdit"
    >
      <template v-if="edit_field === 'book_count'">
        <div class="mt-4 text-h6">{{ $t("admin.books.editCount") }}</div>
        <v-text-field
          :model-value="edit_value"
          @update:model-value="edit_value = $event === '' ? '' : Number($event)"
          :label="$t('admin.books.bookCount')"
          type="number"
          min="0"
          max="100"
          :rules="[(v) => (v >= 0 && v <= 100) || $t('admin.books.bookCountRule')]"
          counter
        ></v-text-field>
      </template>
      <template v-else-if="edit_field === 'title'">
        <div class="mt-4 text-h6">{{ $t("admin.books.editField") }}</div>
        <v-textarea
          :model-value="edit_value"
          @update:model-value="edit_value = $event"
          :label="$t('admin.books.header.title')"
          counter
        ></v-textarea>
      </template>
      <template v-else-if="edit_field === 'authors'">
        <div class="mt-4 text-h6">{{ $t("admin.books.editField") }}</div>
        <v-combobox
          :model-value="edit_value"
          @update:model-value="edit_value = $event"
          :items="edit_value"
          :label="$t('admin.books.header.author')"
          v-model:search="tag_input"
          hide-selected
          multiple
          chips
          item-title="text"
        >
          <template v-slot:no-data>
            <v-list-item>
              <span v-if="!tag_input">{{ $t("admin.books.authorInputHint") }}</span>
              <div v-else>
                <span class="text-body-1">{{ $t("admin.books.addAuthor") }}</span>
                <v-chip color="green-lighten-3" label size="small" rounded>
                  {{ tag_input }}
                </v-chip>
              </div>
            </v-list-item>
          </template>
          <template v-slot:chip="{ props, item }">
            <v-chip v-bind="props" color="green-lighten-3" label size="small">
              {{ item }}
            </v-chip>
          </template>
        </v-combobox>
      </template>
      <template v-else-if="edit_field === 'rating'">
        <div class="mt-4 text-h6">{{ $t("admin.books.editRating") }}</div>
        <AppRating
          :label="$t('admin.books.header.rating')"
          :model-value="toStars(edit_value)"
          @update:model-value="edit_value = fromStars($event)"
          @click.capture="onRatingClick($event, edit_item)"
        />
      </template>
      <template v-else-if="edit_field === 'category'">
        <div class="mt-4 text-h6">{{ $t("admin.books.editCategory") }}</div>
        <v-select
          :items="categories"
          :model-value="edit_value"
          @update:model-value="edit_value = $event"
          color="yellow-accent-4"
          density="compact"
          item-title="text"
        ></v-select>
      </template>
      <template v-else-if="edit_field === 'folder'">
        <div class="mt-4 text-h6">{{ $t("folder.edit") }}</div>
        <FolderEditor
          :model-value="edit_value"
          @update:model-value="edit_value = $event"
          density="compact"
          autofocus
          style="min-width: 280px"
        />
      </template>
      <template v-else-if="edit_field === 'languages'">
        <div class="mt-4 text-h6">{{ $t("admin.books.editLanguage") }}</div>
        <v-select
          :items="languageOptions"
          item-title="name"
          item-value="code"
          :model-value="edit_value"
          @update:model-value="edit_value = $event"
          color="yellow-accent-4"
          density="compact"
        ></v-select>
      </template>
      <template v-else-if="edit_field === 'series'">
        <div class="mt-4 text-h6">{{ $t("admin.books.editField") }}</div>
        <v-text-field
          :model-value="edit_value"
          @update:model-value="edit_value = $event"
          :label="$t('admin.books.header.series')"
          counter
        ></v-text-field>
      </template>
      <template v-else-if="edit_field === 'publisher'">
        <div class="mt-4 text-h6">{{ $t("admin.books.editField") }}</div>
        <v-text-field
          :model-value="edit_value"
          @update:model-value="edit_value = $event"
          :label="$t('admin.books.header.publisher')"
          counter
        ></v-text-field>
      </template>
      <template v-else-if="edit_field === 'tags'">
        <div class="mt-4 text-h6">{{ $t("admin.books.editField") }}</div>
        <v-combobox
          :model-value="edit_value"
          @update:model-value="edit_value = $event"
          :items="edit_value"
          :label="$t('admin.books.tagsLabel')"
          v-model:search="tag_input"
          hide-selected
          multiple
          chips
          item-title="text"
        >
          <template v-slot:no-data>
            <v-list-item>
              <span v-if="!tag_input">{{ $t("admin.books.tagInputHint") }}</span>
              <div v-else>
                <span class="text-body-1">{{ $t("admin.books.addTag") }}</span>
                <v-chip color="green-lighten-3" label size="small" rounded>
                  {{ tag_input }}
                </v-chip>
              </div>
            </v-list-item>
          </template>
          <template v-slot:chip="{ props, item }">
            <v-chip v-bind="props" color="green-lighten-3" label size="small">
              {{ item }}
            </v-chip>
          </template>
        </v-combobox>
      </template>
      <template v-else-if="edit_field === 'comments'">
        <div class="mt-4 text-h6">{{ $t("admin.books.editField") }}</div>
        <v-textarea
          :model-value="edit_value"
          @update:model-value="edit_value = $event"
          :label="$t('admin.books.header.comments')"
        ></v-textarea>
      </template>
    </AppDialog>

    <!-- 提醒拉取图书的规则说明 -->
    <AppDialog
      v-model="meta_dialog"
      type="confirm"
      :title="$t('admin.books.reminderTitle')"
      color="primary"
      width="500"
      transition="dialog-bottom-transition"
      :dismiss-label="$t('admin.books.cancel')"
      :confirm-text="$t('admin.books.execute')"
      @confirm="autoFill"
    >
      <p v-if="books_selected.length > 0">
        {{ $t("admin.books.reminder.descriptionSelected") }}
      </p>
      <p v-else>
        {{ $t("admin.books.reminder.description") }}
      </p>
      <p>{{ $t("admin.books.reminder.rule1") }}</p>
      <p>{{ $t("admin.books.reminder.rule2") }}</p>
      <p>{{ $t("admin.books.reminder.rule3") }}</p>
      <p>
        {{ $t("admin.books.reminder.estimate", { minutes: auto_fill_mins }) }}
      </p>
    </AppDialog>

    <!-- 取消任务确认对话框 -->
    <AppDialog
      v-model="cancel_dialog"
      type="confirm"
      :title="$t('admin.books.reminderTitle')"
      color="orange-darken-4"
      confirm-dark
      width="500"
      transition="dialog-bottom-transition"
      :dismiss-label="$t('admin.books.cancel')"
      :confirm-text="$t('admin.books.cancelTask')"
      @confirm="cancelFillTasks"
    >
      <p>{{ $t("admin.books.cancelTaskConfirm") }}</p>
    </AppDialog>

    <!-- 批量设置目录 -->
    <AppDialog
      v-model="folder_batch_dialog"
      type="action"
      :title="$t('folder.batchSet')"
      icon="mdi-folder-outline"
      color="primary"
      width="480"
      :confirm-text="$t('folder.save')"
      :confirm-loading="folder_batch_saving"
      :confirm-disabled="!folder_batch_valid"
      @confirm="setFolderBatch"
    >
      <p>{{ $t("folder.batchHint", { count: books_selected.length }) }}</p>
      <FolderEditor
        v-if="folder_batch_dialog"
        v-model="folder_batch_value"
        @valid-change="folder_batch_valid = $event"
      />
    </AppDialog>

    <!-- 批量添加到书单 -->
    <AppDialog
      v-model="booklist_batch_dialog"
      type="action"
      :title="$t('admin.books.addToBooklist')"
      icon="mdi-playlist-plus"
      color="primary"
      width="480"
      :confirm-text="$t('admin.books.addToBooklistConfirm')"
      :confirm-loading="booklist_batch_saving"
      :confirm-disabled="!booklist_batch_selected"
      @confirm="addSelectedToBooklist"
    >
      <p>
        {{
          $t("admin.books.addToBooklistHint", {
            count: books_selected.length,
          })
        }}
      </p>
      <v-progress-circular
        v-if="booklist_batch_loading"
        indeterminate
        color="primary"
        class="d-block mx-auto my-4"
      ></v-progress-circular>
      <p v-else-if="booklist_batch_options.length === 0" class="text-medium-emphasis my-4">
        {{ $t("admin.books.noBooklists") }}
      </p>
      <v-select
        v-else
        v-model="booklist_batch_selected"
        :items="booklist_batch_options"
        item-title="name"
        item-value="id"
        :label="$t('admin.books.selectBooklist')"
        variant="outlined"
        density="compact"
        hide-details
      ></v-select>
    </AppDialog>

    <!-- 图书类型互转确认对话框 -->
    <AppDialog
      v-model="exchange_type_dialog"
      type="confirm"
      :title="$t('admin.books.reminderTitle')"
      color="orange-darken-4"
      confirm-dark
      width="500"
      transition="dialog-bottom-transition"
      :dismiss-label="$t('admin.books.cancel')"
      :confirm-text="$t('admin.books.execute')"
      @confirm="exchangeBookType"
    >
      <p>{{ $t("admin.books.exchangeTypeConfirm") }}</p>
    </AppDialog>

    <!-- 清理稀少标签确认对话框 -->
    <AppDialog
      v-model="clear_rare_tags_dialog"
      type="confirm"
      :title="$t('admin.books.reminderTitle')"
      color="orange-darken-4"
      confirm-dark
      width="500"
      transition="dialog-bottom-transition"
      :dismiss-label="$t('admin.books.cancel')"
      :confirm-text="$t('admin.books.execute')"
      @confirm="clearRareTags"
    >
      <p>{{ $t("admin.books.clearRareTagsConfirm") }}</p>
    </AppDialog>

    <!-- 转EPUB确认对话框 -->
    <AppDialog
      v-model="kindle_convert_dialog"
      type="confirm"
      :title="$t('admin.books.reminderTitle')"
      color="info"
      width="500"
      transition="dialog-bottom-transition"
      :dismiss-label="$t('admin.books.cancel')"
      :confirm-text="$t('admin.books.execute')"
      @confirm="epubConvert"
    >
      <p v-if="books_selected.length > 0">
        {{
          $t("admin.books.epubConvertSelectedConfirm", {
            count: books_selected.length,
          })
        }}
      </p>
      <p v-else>
        {{ $t("admin.books.epubConvertAllConfirm") }}
      </p>
    </AppDialog>

    <!-- 更新拼音书名确认对话框 -->
    <AppDialog
      v-model="update_title_sort_dialog"
      type="confirm"
      :title="$t('admin.books.reminderTitle')"
      color="info"
      width="500"
      transition="dialog-bottom-transition"
      :dismiss-label="$t('admin.books.cancel')"
      :confirm-text="$t('admin.books.execute')"
      @confirm="updateTitleSort"
    >
      <p v-if="books_selected.length > 0">
        {{
          $t("admin.books.updateTitleSortSelectedConfirm", {
            count: books_selected.length,
          })
        }}
      </p>
      <p v-else>
        {{ $t("admin.books.updateTitleSortAllConfirm") }}
      </p>
    </AppDialog>

    <!-- 提取目录信息确认对话框 -->
    <AppDialog
      v-model="extract_catalog_dialog"
      type="confirm"
      :title="$t('admin.books.reminderTitle')"
      color="info"
      width="500"
      transition="dialog-bottom-transition"
      :dismiss-label="$t('admin.books.cancel')"
      :confirm-text="$t('admin.books.execute')"
      @confirm="extractCatalogBatch"
    >
      <p v-if="books_selected.length > 0">
        {{
          $t("admin.books.extractCatalogSelectedConfirm", {
            count: books_selected.length,
          })
        }}
      </p>
      <p v-else>
        {{ $t("admin.books.extractCatalogAllConfirm") }}
      </p>
    </AppDialog>

    <!-- 统计字数确认对话框 -->
    <AppDialog
      v-model="extract_word_count_dialog"
      type="confirm"
      :title="$t('admin.books.reminderTitle')"
      color="info"
      width="500"
      transition="dialog-bottom-transition"
      :dismiss-label="$t('admin.books.cancel')"
      :confirm-text="$t('admin.books.execute')"
      @confirm="extractWordCountBatch"
    >
      <p v-if="books_selected.length > 0">
        {{
          $t("admin.books.extractWordCountSelectedConfirm", {
            count: books_selected.length,
          })
        }}
      </p>
      <p v-else>
        {{ $t("admin.books.extractWordCountAllConfirm") }}
      </p>
    </AppDialog>

    <!-- 清理无效记录确认对话框 -->
    <AppDialog
      v-model="clear_invalid_items_dialog"
      type="confirm"
      :title="$t('admin.books.reminderTitle')"
      color="orange-darken-4"
      confirm-dark
      width="500"
      transition="dialog-bottom-transition"
      :dismiss-label="$t('admin.books.cancel')"
      :confirm-text="$t('admin.books.execute')"
      @confirm="clearInvalidItems"
    >
      <p>{{ $t("admin.books.clearInvalidItemsConfirm") }}</p>
    </AppDialog>

    <!-- 删除单本书籍确认对话框 -->
    <AppDialog
      v-model="delete_book_dialog"
      type="confirm"
      :title="$t('admin.books.reminderTitle')"
      color="deep-orange"
      confirm-dark
      width="500"
      transition="dialog-bottom-transition"
      :dismiss-label="$t('admin.books.cancel')"
      :confirm-text="$t('admin.books.confirmDelete')"
      @confirm="deleteBook"
    >
      <p>{{ $t("admin.books.deleteBookConfirm") }}</p>
    </AppDialog>

    <!-- 批量删除书籍确认对话框 -->
    <AppDialog
      v-model="delete_selected_books_dialog"
      type="confirm"
      :title="$t('admin.books.reminderTitle')"
      color="deep-orange"
      confirm-dark
      width="500"
      transition="dialog-bottom-transition"
      :dismiss-label="$t('admin.books.cancel')"
      :confirm-text="$t('admin.books.confirmDelete')"
      @confirm="deleteSelectedBooks"
    >
      <p>
        {{
          $t("admin.books.deleteSelectedBooksConfirm", {
            count: books_selected.length,
          })
        }}
      </p>
    </AppDialog>
  </v-card>
</template>

<script>
import { languageOptions } from "~/utils/languageCodes";
import { toStars, fromStars } from "~/utils/rating";
import SearchBar from "~/components/SearchBar.vue";
import WordCountIcon from "~/components/WordCountIcon.vue";

export default {
  components: { SearchBar, WordCountIcon },
  data: () => ({
    snack: false,
    snackColor: "",
    snackText: "",
    meta_dialog: false,
    cancel_dialog: false,
    exchange_type_dialog: false,
    clear_rare_tags_dialog: false,
    kindle_convert_dialog: false,
    update_title_sort_dialog: false,
    extract_catalog_dialog: false,
    extract_word_count_dialog: false,
    clear_invalid_items_dialog: false,
    delete_book_dialog: false,
    delete_selected_books_dialog: false,
    folder_batch_dialog: false,
    folder_batch_value: "",
    folder_batch_valid: true,
    folder_batch_saving: false,
    booklist_batch_dialog: false,
    booklist_batch_loading: false,
    booklist_batch_saving: false,
    booklist_batch_selected: null,
    booklist_batch_options: [],
    book_pending_delete: null,
    adding_book: false,
    jumpPage: 1,
    books_selected: [],
    tag_input: null,
    edit_dialog: false,
    edit_item: null,
    edit_field: "",
    edit_value: null,
    search: "",
    apiSearch: "",
    searchCategory: "title",
    searchCategories: [
      { value: "title", label: "appHeader.searchTitle" },
      { value: "title_sort", label: "appHeader.searchTitleSort" },
      { value: "author", label: "appHeader.searchAuthor" },
      { value: "isbn", label: "appHeader.searchISBN" },
      { value: "comments", label: "appHeader.searchComments" },
      { value: "tags", label: "appHeader.searchTags" },
      { value: "series", label: "appHeader.searchSeries" },
      { value: "all", label: "appHeader.searchAll" },
    ],
    book_type_filter: -1,
    items: [],
    total: 0,
    loading: false,
    scraping: false,
    ai_scraping: false,
    options: {
      page: 1,
      itemsPerPage: 100,
      sortBy: [{ key: "id", order: "desc" }],
    },
    use_dynamic_cover: false,
    progress: {
      count_total: 0,
      count_processed: 0,
      count_done: 0,
      count_failed: 0,
      count_skipped: 0,
    },
    ai_progress: {
      count_total: 0,
      count_processed: 0,
      count_done: 0,
      count_failed: 0,
      count_skipped: 0,
    },
    categories: [],
    languageOptions,
  }),
  created() {
    this.checkCurrentState();
    this.checkAIState();
    this.getSettings();
    this.getDataFromApi();
  },
  watch: {
    options: {
      handler() {
        this.getDataFromApi();
      },
      deep: true,
    },
    book_type_filter() {
      this.getDataFromApi();
    },
    "options.page"(val) {
      this.jumpPage = val || 1;
    },
  },
  computed: {
    allowFolder() {
      return !!this.$store.state.sys?.allow?.folder;
    },
    allowPhysicalBooks() {
      return !!(this.$store.state.sys && this.$store.state.sys.allow && this.$store.state.sys.allow.physical_books);
    },
    // 模块级开关：关闭时批量互转入口与 AI 批量更新入口一并消失
    physicalModuleOn() {
      const mods = (this.$store.state.sys && this.$store.state.sys.modules) || {};
      return mods.physical !== false;
    },
    aiModuleOn() {
      const mods = (this.$store.state.sys && this.$store.state.sys.modules) || {};
      return mods.ai !== false;
    },
    sharedReadingModuleOn() {
      const mods = (this.$store.state.sys && this.$store.state.sys.modules) || {};
      return mods.shared_reading !== false;
    },
    totalPages() {
      const { itemsPerPage = 100 } = this.options;
      if (itemsPerPage <= 0) return 1;
      return Math.ceil(this.total / itemsPerPage) || 1;
    },
    auto_fill_mins: function () {
      const selectedCount = this.books_selected.length > 0 ? this.books_selected.length : this.total;
      if (selectedCount > 0) {
        return Math.floor(selectedCount / 60) + 1;
      }
      return Math.floor(this.total / 60) + 1;
    },
    progressPercent() {
      if (!this.progress.count_total) {
        return 0;
      }
      const pct = Math.round((this.progress.count_processed / this.progress.count_total) * 100);
      if (pct < 0) return 0;
      if (pct > 100) return 100;
      return pct;
    },
    aiProgressPercent() {
      if (!this.ai_progress.count_total) {
        return 0;
      }
      const pct = Math.round((this.ai_progress.count_processed / this.ai_progress.count_total) * 100);
      if (pct < 0) return 0;
      if (pct > 100) return 100;
      return pct;
    },
    anyTaskRunning() {
      return this.scraping || this.ai_scraping;
    },
    responsiveHeaders: function () {
      // 根据屏幕宽度返回不同的headers配置
      if (this.$vuetify.display.xs) {
        // 超小屏幕（手机）：显示封面、ID、书名、作者、分类和操作
        return [
          {
            title: this.$t("admin.books.header.cover"),
            sortable: false,
            key: "img",
            width: "40px",
          },
          {
            title: this.$t("admin.books.header.id"),
            sortable: true,
            key: "id",
            width: "50px",
          },
          {
            title: this.$t("admin.books.header.title"),
            sortable: true,
            key: "title",
          },
          {
            title: this.$t("admin.books.header.author"),
            sortable: true,
            key: "author",
            width: "80px",
          },
          {
            title: this.$t("admin.books.header.category"),
            sortable: false,
            key: "category",
            width: "70px",
          },
          {
            title: this.$t("admin.books.header.actions"),
            sortable: false,
            key: "actions",
            width: "60px",
          },
        ];
      } else if (this.$vuetify.display.sm) {
        // 小屏幕（平板）：显示核心信息（含分类）
        return [
          {
            title: this.$t("admin.books.header.cover"),
            sortable: false,
            key: "img",
            width: "70px",
          },
          {
            title: this.$t("admin.books.header.id"),
            sortable: true,
            key: "id",
            width: "60px",
          },
          ...(this.allowPhysicalBooks
            ? [
                {
                  title: this.$t("admin.books.header.type"),
                  sortable: false,
                  key: "book_type",
                  width: "70px",
                },
              ]
            : []),
          {
            title: this.$t("admin.books.header.title"),
            sortable: true,
            key: "title",
          },
          {
            title: this.$t("admin.books.header.author"),
            sortable: true,
            key: "author",
            width: "100px",
          },
          {
            title: this.$t("admin.books.header.category"),
            sortable: false,
            key: "category",
            width: "80px",
          },
          {
            title: this.$t("admin.books.header.actions"),
            sortable: false,
            key: "actions",
            width: "80px",
          },
        ];
      } else {
        // 中等屏幕及以上：显示所有列
        return this.headers;
      }
    },
    headers: function () {
      return [
        {
          title: this.$t("admin.books.header.cover"),
          sortable: false,
          key: "img",
          width: "80px",
        },
        {
          title: this.$t("admin.books.header.id"),
          sortable: true,
          key: "id",
          width: "80px",
        },
        ...(this.allowPhysicalBooks
          ? [
              {
                title: this.$t("admin.books.header.type"),
                sortable: false,
                key: "book_type",
                width: "80px",
              },
            ]
          : []),
        ...(this.allowPhysicalBooks
          ? [
              {
                title: this.$t("admin.books.header.count"),
                sortable: false,
                key: "book_count",
                width: "70px",
              },
            ]
          : []),
        {
          title: this.$t("admin.books.header.title"),
          sortable: true,
          key: "title",
        },
        {
          title: this.$t("admin.books.header.author"),
          sortable: true,
          key: "author",
          width: "100px",
        },
        {
          title: this.$t("admin.books.header.category"),
          sortable: false,
          key: "category",
          width: "80px",
        },
        ...(this.allowFolder
          ? [
              {
                title: this.$t("folder.header"),
                sortable: false,
                key: "folder",
                width: "100px",
              },
            ]
          : []),
        {
          title: this.$t("admin.books.header.language"),
          sortable: false,
          key: "language",
          width: "60px",
        },
        {
          title: this.$t("admin.books.header.series"),
          sortable: false,
          key: "series",
          width: "80px",
        },
        {
          title: this.$t("admin.books.header.rating"),
          sortable: false,
          key: "rating",
          width: "60px",
        },
        {
          title: this.$t("admin.books.header.publisher"),
          sortable: false,
          key: "publisher",
        },
        {
          title: this.$t("admin.books.header.tags"),
          sortable: true,
          key: "tags",
          width: "100px",
        },
        {
          title: this.$t("admin.books.header.comments"),
          sortable: true,
          key: "comments",
        },
        {
          title: this.$t("admin.books.header.actions"),
          sortable: false,
          key: "actions",
        },
      ];
    },
    editTitle() {
      const titles = {
        book_count: "admin.books.editCount",
        title: "admin.books.header.title",
        authors: "admin.books.header.author",
        rating: "admin.books.editRating",
        category: "admin.books.editCategory",
        folder: "folder.edit",
        languages: "admin.books.editLanguage",
        series: "admin.books.header.series",
        publisher: "admin.books.header.publisher",
        tags: "admin.books.tagsLabel",
        comments: "admin.books.header.comments",
      };
      return titles[this.edit_field] ? this.$t(titles[this.edit_field]) : "";
    },
  },
  methods: {
    toStars,
    fromStars,
    editTrigger(item, field) {
      return {
        class: "book-edit-trigger",
        role: "button",
        tabindex: 0,
        onClick: (event) => {
          event.stopPropagation();
          this.openEdit(item, field);
        },
        onKeydown: (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            event.stopPropagation();
            this.openEdit(item, field);
          }
        },
      };
    },
    openEdit(item, field) {
      this.edit_item = item;
      this.edit_field = field;
      this.edit_value = Array.isArray(item[field]) ? [...item[field]] : item[field];
      this.edit_dialog = true;
    },
    confirmEdit() {
      const item = this.edit_item;
      const field = this.edit_field;
      if (!item || !field) return;
      item[field] = Array.isArray(this.edit_value) ? [...this.edit_value] : this.edit_value;
      if (field === "folder") {
        this.saveFolder(item);
      } else {
        this.save(item, field);
      }
      this.edit_dialog = false;
    },
    setItemsPerPage(value) {
      this.options = { ...this.options, page: 1, itemsPerPage: value };
    },
    goToPage() {
      const page = parseInt(this.jumpPage);
      if (!isNaN(page) && page >= 1 && page <= this.totalPages) {
        this.options = { ...this.options, page };
      } else {
        this.jumpPage = this.options.page || 1;
      }
    },
    getDataFromApi() {
      this.loading = true;
      const { sortBy, page, itemsPerPage } = this.options;
      const sortItem = Array.isArray(sortBy) ? sortBy[0] : sortBy;
      const sort = typeof sortItem === "string" ? sortItem : sortItem?.key;
      const desc = sortItem && typeof sortItem === "object" ? sortItem.order === "desc" : this.options.sortDesc;

      var data = new URLSearchParams();
      if (page != undefined) {
        data.append("page", page);
      }
      if (sort != undefined) data.append("sort", sort);
      if (desc != undefined) data.append("desc", desc);
      if (itemsPerPage != undefined) {
        data.append("num", itemsPerPage);
      }
      if (this.apiSearch != undefined) {
        data.append("search", this.apiSearch);
      }
      if (this.book_type_filter != undefined && this.book_type_filter != -1) {
        data.append("type", this.book_type_filter);
      }
      this.$backend("/admin/book/list?" + data.toString())
        .then((rsp) => {
          if (rsp.err != "ok") {
            this.items = [];
            this.total = 0;
            this.$alert("error", rsp.msg);
            return false;
          }
          this.items = rsp.items;
          this.total = rsp.total;
        })
        .finally(() => {
          this.loading = false;
        });
    },
    doSearch({ fullQuery }) {
      // fullQuery 带分类前缀（如 title:foo），仅用于 API 参数，不回写搜索框
      this.apiSearch = fullQuery || "";
      this.getDataFromApi();
    },

    // 通用方法：获取选中书籍的ID列表
    getSelectedBookIds() {
      if (this.books_selected.length == 0) {
        this.$alert("info", this.$t("admin.books.noSelectedBook"));
        return null;
      }
      return this.books_selected.slice();
    },

    // 通用方法：处理API响应
    handleApiResponse(rsp, successMessage = null) {
      if (rsp.err != "ok") {
        this.$alert("error", rsp.msg);
        return false;
      } else if (successMessage) {
        this.snack = true;
        this.snackColor = "success";
        this.snackText = successMessage || rsp.msg;
      }
      return true;
    },

    showDeleteSelectedBooksDialog() {
      const bookIds = this.getSelectedBookIds();
      if (!bookIds) return;
      this.delete_selected_books_dialog = true;
    },

    deleteSelectedBooks() {
      const bookIds = this.getSelectedBookIds();
      this.delete_selected_books_dialog = false;
      if (!bookIds) return;

      this.loading = true;
      this.$backend("/admin/books/delete", {
        method: "POST",
        body: JSON.stringify({ idlist: bookIds }),
      })
        .then((rsp) => {
          this.handleApiResponse(rsp);
          this.books_selected = [];
          this.getDataFromApi();
        })
        .finally(() => {
          this.loading = false;
        });
    },

    showDialogAutoFile() {
      this.meta_dialog = true;
    },

    showFolderBatchDialog() {
      this.folder_batch_value = "";
      this.folder_batch_dialog = true;
    },

    saveFolder(book) {
      this.$backend(`/book/${book.id}/folder`, {
        method: "POST",
        body: JSON.stringify({ folder: book.folder || "" }),
      }).then((rsp) => {
        if (rsp.err !== "ok") {
          this.$alert("error", rsp.msg || this.$t("folder.invalid"));
          this.getDataFromApi();
        }
      });
    },

    setFolderBatch() {
      this.folder_batch_saving = true;
      this.$backend("/book/folder", {
        method: "POST",
        body: JSON.stringify({
          ids: this.books_selected,
          folder: this.folder_batch_value,
        }),
      })
        .then((rsp) => {
          if (this.handleApiResponse(rsp)) {
            this.folder_batch_dialog = false;
            this.books_selected = [];
            this.getDataFromApi();
          }
        })
        .finally(() => {
          this.folder_batch_saving = false;
        });
    },

    showBooklistBatchDialog() {
      const bookIds = this.getSelectedBookIds();
      if (!bookIds) return;
      this.booklist_batch_selected = null;
      this.booklist_batch_dialog = true;
      this.fetchBooklistOptions();
    },

    fetchBooklistOptions() {
      this.booklist_batch_loading = true;
      this.$backend("/booklists/mine")
        .then((rsp) => {
          if (rsp.err === "ok") {
            this.booklist_batch_options = rsp.booklists || [];
          } else {
            this.booklist_batch_options = [];
            this.$alert("error", rsp.msg || this.$t("message.operationFailed"));
          }
        })
        .catch(() => {
          this.booklist_batch_options = [];
          this.$alert("error", this.$t("message.networkError"));
        })
        .finally(() => {
          this.booklist_batch_loading = false;
        });
    },

    addSelectedToBooklist() {
      const bookIds = this.books_selected.slice();
      const booklistId = this.booklist_batch_selected;
      if (!booklistId || bookIds.length === 0) return;
      this.booklist_batch_saving = true;
      this.$backend(`/booklist/${booklistId}/books/add`, {
        method: "POST",
        body: JSON.stringify({ book_ids: bookIds }),
      })
        .then((rsp) => {
          if (rsp.err !== "ok") {
            this.$alert("error", rsp.msg || this.$t("message.operationFailed"));
            return;
          }
          this.booklist_batch_dialog = false;
          this.books_selected = [];
          this.$alert("success", rsp.msg || this.$t("message.operationSuccess"));
        })
        .catch(() => {
          this.$alert("error", this.$t("message.networkError"));
        })
        .finally(() => {
          this.booklist_batch_saving = false;
        });
    },

    showExchangeTypeDialog() {
      this.exchange_type_dialog = true;
    },

    showClearRareTagsDialog() {
      this.clear_rare_tags_dialog = true;
    },

    showEpubConvertDialog() {
      this.kindle_convert_dialog = true;
    },

    showUpdateTitleSortDialog() {
      this.update_title_sort_dialog = true;
    },

    showExtractCatalogDialog() {
      this.extract_catalog_dialog = true;
    },

    showExtractWordCountDialog() {
      this.extract_word_count_dialog = true;
    },

    showClearInvalidItemsDialog() {
      this.clear_invalid_items_dialog = true;
    },

    clearInvalidItems() {
      this.loading = true;
      this.clear_invalid_items_dialog = false;
      this.$alert("info", this.$t("admin.books.clearInvalidItemsProcessing"));
      this.$backend("/admin/clear/invalid/items", {
        method: "POST",
        body: JSON.stringify({}),
      })
        .then((rsp) => {
          this.handleApiResponse(rsp);
          if (rsp.err === "ok") {
            this.$alert("success", rsp.msg);
          }
          this.getDataFromApi();
        })
        .finally(() => {
          this.loading = false;
        });
    },

    epubConvert() {
      this.loading = true;
      this.kindle_convert_dialog = false;

      const body = {};
      if (this.books_selected.length > 0) {
        body.idlist = this.books_selected;
      }

      this.$backend("/admin/book/epubconvert", {
        method: "POST",
        body: JSON.stringify(body),
      })
        .then((rsp) => {
          this.handleApiResponse(rsp);
          this.books_selected = [];
          this.getDataFromApi();
          this.$alert("success", rsp.msg);
        })
        .finally(() => {
          this.loading = false;
        });
    },

    updateAllMeta() {
      this.loading = true;
      this.$backend("/admin/book/update_all_meta", {
        method: "POST",
        body: JSON.stringify({}),
      })
        .then((rsp) => {
          this.handleApiResponse(rsp);
          this.$alert("success", rsp.msg);
        })
        .finally(() => {
          this.loading = false;
        });
    },

    updateWithDynamicCover() {
      this.loading = true;
      const body = {};
      body.idlist = this.getSelectedBookIds() || "all";
      this.$backend("/admin/book/update_all_dynamic_cover", {
        method: "POST",
        body: JSON.stringify(body),
      })
        .then((rsp) => {
          this.handleApiResponse(rsp);
          this.$alert("success", rsp.msg);
        })
        .finally(() => {
          this.loading = false;
        });
    },

    resetDynamicCover() {
      this.loading = true;
      const body = {};
      body.idlist = this.getSelectedBookIds() || "all";
      this.$backend("/admin/book/reset_cover", {
        method: "POST",
        body: JSON.stringify(body),
      })
        .then((rsp) => {
          this.handleApiResponse(rsp);
          this.$alert("success", rsp.msg);
        })
        .finally(() => {
          this.loading = false;
        });
    },

    updateTitleSort() {
      this.loading = true;
      this.update_title_sort_dialog = false;

      const body = {};
      if (this.books_selected.length > 0) {
        body.idlist = this.books_selected;
      }

      this.$backend("/admin/book/update_title_sort", {
        method: "POST",
        body: JSON.stringify(body),
      })
        .then((rsp) => {
          this.handleApiResponse(rsp);
          this.books_selected = [];
          this.getDataFromApi();
          this.$alert("success", rsp.msg);
        })
        .finally(() => {
          this.loading = false;
        });
    },

    extractCatalogBatch() {
      this.loading = true;
      this.extract_catalog_dialog = false;

      const body = {};
      if (this.books_selected.length > 0) {
        body.idlist = this.books_selected;
      }

      this.$backend("/book/catalog/batch", {
        method: "POST",
        body: JSON.stringify(body),
      })
        .then((rsp) => {
          this.handleApiResponse(rsp);
          if (rsp.err === "ok") {
            this.$alert("success", rsp.msg);
          }
          this.books_selected = [];
          this.getDataFromApi();
        })
        .finally(() => {
          this.loading = false;
        });
    },

    extractWordCountBatch() {
      this.loading = true;
      this.extract_word_count_dialog = false;

      const body = {};
      if (this.books_selected.length > 0) {
        body.idlist = this.books_selected;
      }

      this.$backend("/book/word_count/batch", {
        method: "POST",
        body: JSON.stringify(body),
      })
        .then((rsp) => {
          this.handleApiResponse(rsp);
          if (rsp.err === "ok") {
            this.$alert("success", rsp.msg);
          }
          this.books_selected = [];
          this.getDataFromApi();
        })
        .finally(() => {
          this.loading = false;
        });
    },

    clearRareTags() {
      this.loading = true;
      this.clear_rare_tags_dialog = false;
      this.$backend("/clear_rare_tags", {
        method: "POST",
        body: JSON.stringify({}),
      })
        .then((rsp) => {
          if (this.handleApiResponse(rsp)) {
            this.checkCurrentState();
          }
          this.getDataFromApi();
        })
        .finally(() => {
          this.loading = false;
        });
    },

    exchangeBookType() {
      const bookIds = this.getSelectedBookIds();
      if (!bookIds) return;

      this.loading = true;
      this.exchange_type_dialog = false;
      this.$backend("/book/exchange_type", {
        method: "POST",
        body: JSON.stringify({ idlist: bookIds }),
      })
        .then((rsp) => {
          this.handleApiResponse(rsp);
          this.books_selected = [];
          this.getDataFromApi();
          this.$alert("success", rsp.msg);
        })
        .finally(() => {
          this.loading = false;
        });
    },

    saveMetaToFiles() {
      const bookIds = this.getSelectedBookIds();
      if (!bookIds) return;

      this.loading = true;
      this.$backend("/admin/books/save_meta", {
        method: "POST",
        body: JSON.stringify({ idlist: bookIds }),
      })
        .then((rsp) => {
          this.handleApiResponse(rsp, this.$t("admin.books.saveMetaSuccess"));
          this.books_selected = [];
        })
        .finally(() => {
          this.loading = false;
        });
    },

    autoFill() {
      const idlist = this.getSelectedBookIds();
      this.$backend("/admin/book/fill", {
        method: "POST",
        body: JSON.stringify({ idlist: idlist || "all" }),
      }).then((rsp) => {
        this.meta_dialog = false;
        if (rsp.err != "ok") {
          this.$alert("error", rsp.msg);
          return;
        }
        this.$alert("success", rsp.msg);
        // Start checking status
        this.checkCurrentState();
        setTimeout(() => this.checkCurrentState(), 1000);
      });
    },

    aiFill() {
      const idlist = this.getSelectedBookIds();
      if (!idlist) return;
      this.$backend("/admin/book/aifill", {
        method: "POST",
        body: JSON.stringify({ idlist }),
      }).then((rsp) => {
        if (rsp.err != "ok") {
          this.$alert("error", rsp.msg);
          return;
        }
        this.$alert("success", rsp.msg);
        this.checkAIState();
        setTimeout(() => this.checkAIState(), 1000);
      });
    },

    cancelFillTasks() {
      this.cancel_dialog = false;
      const requests = [];
      if (this.scraping) {
        requests.push(
          this.$backend("/admin/book/fill", {
            method: "POST",
            body: JSON.stringify({ cancel: true }),
          }),
        );
      }
      if (this.ai_scraping) {
        requests.push(
          this.$backend("/admin/book/aifill", {
            method: "POST",
            body: JSON.stringify({ cancel: true }),
          }),
        );
      }
      Promise.all(requests).then((rsps) => {
        const ok = rsps.find((rsp) => rsp.err === "ok");
        if (ok) {
          this.$alert("success", ok.msg);
        } else if (rsps.length > 0) {
          this.$alert("error", rsps[0].msg);
        }
      });
    },

    showDeleteBookDialog(book) {
      this.book_pending_delete = book;
      this.delete_book_dialog = true;
    },

    deleteBook() {
      const book = this.book_pending_delete;
      this.delete_book_dialog = false;
      if (!book) return;

      this.loading = true;
      this.$backend("/book/" + book.id + "/delete", {
        method: "POST",
        body: "",
      })
        .then((rsp) => {
          this.handleApiResponse(rsp);
          this.getDataFromApi();
        })
        .finally(() => {
          this.loading = false;
          this.book_pending_delete = null;
        });
    },

    onRatingClick(event, item) {
      const icons = Array.prototype.slice.call(event.currentTarget.children);
      const index = icons.findIndex((el) => el === event.target || el.contains(event.target));
      if (toStars(item.rating) !== 1 || index !== 0) return;
      event.stopPropagation();
      item.rating = 0;
    },
    save(book, field) {
      var edit = {};
      edit[field] = book[field];
      // If books_selected is more than 1 means batch update
      if (this.books_selected.length > 1) {
        edit["ids"] = this.books_selected;
      }
      this.saving = true;
      this.$backend("/book/" + book.id + "/edit", {
        method: "POST",
        body: JSON.stringify(edit),
      }).then((rsp) => {
        if (this.handleApiResponse(rsp)) {
          // Update the updated books in the response
          if (this.books_selected.length > 1 && rsp.books?.length > 0) {
            const selectedSet = new Set(this.books_selected);
            this.items.forEach((book) => {
              if (selectedSet.has(book.id) && rsp.books.includes(book.id)) {
                book[field] = edit[field];
              }
            });
          }
        }
      });
    },
    checkStatusInLoop(url, callback) {
      setTimeout(() => {
        this.$backend(url).then((rsp) => {
          if (rsp.err != "ok") {
            this.$alert("error", rsp.msg);
            return;
          }
          if (callback(rsp)) {
            setTimeout(() => {
              this.checkStatusInLoop(url, callback);
            }, 1000);
          } else {
            this.getDataFromApi();
          }
        });
      }, 2000);
    },
    checkCurrentState() {
      if (this.scraping) return;
      this.$backend("/admin/book/fill", {
        method: "GET",
      }).then((rsp) => {
        if (rsp.err !== "ok" || !rsp.status) {
          return;
        }
        // Check if scraping is in progress
        if (rsp.status.running) {
          this.scraping = true;
          this.checkStatusInLoop("/admin/book/fill", (rsp) => {
            this.progress.count_total = rsp.status.total || 0;
            this.progress.count_failed = rsp.status.fail || 0;
            this.progress.count_skipped = rsp.status.skip || 0;
            this.progress.count_done = rsp.status.done || 0;
            this.progress.count_processed = (rsp.status.done || 0) + (rsp.status.fail || 0) + (rsp.status.skip || 0);
            if (!rsp.status.running) {
              this.scraping = false;
              this.progress.count_total = 0;
              this.progress.count_processed = 0;
              this.progress.count_done = 0;
              this.progress.count_failed = 0;
              this.progress.count_skipped = 0;
              return false;
            }
            return true;
          });
        } else {
          this.scraping = false;
          this.progress.count_total = 0;
          this.progress.count_processed = 0;
          this.progress.count_done = 0;
          this.progress.count_failed = 0;
          this.progress.count_skipped = 0;
        }
      });
    },
    checkAIState() {
      if (!this.aiModuleOn || this.ai_scraping) return;
      this.$backend("/admin/book/aifill", {
        method: "GET",
      }).then((rsp) => {
        if (rsp.err !== "ok" || !rsp.status) {
          return;
        }
        if (rsp.status.running) {
          this.ai_scraping = true;
          this.checkStatusInLoop("/admin/book/aifill", (rsp) => {
            this.ai_progress.count_total = rsp.status.total || 0;
            this.ai_progress.count_failed = rsp.status.fail || 0;
            this.ai_progress.count_skipped = rsp.status.skip || 0;
            this.ai_progress.count_done = rsp.status.done || 0;
            this.ai_progress.count_processed = (rsp.status.done || 0) + (rsp.status.fail || 0) + (rsp.status.skip || 0);
            if (!rsp.status.running) {
              this.ai_scraping = false;
              this.ai_progress.count_total = 0;
              this.ai_progress.count_processed = 0;
              this.ai_progress.count_done = 0;
              this.ai_progress.count_failed = 0;
              this.ai_progress.count_skipped = 0;
              return false;
            }
            return true;
          });
        } else {
          this.ai_scraping = false;
          this.ai_progress.count_total = 0;
          this.ai_progress.count_processed = 0;
          this.ai_progress.count_done = 0;
          this.ai_progress.count_failed = 0;
          this.ai_progress.count_skipped = 0;
        }
      });
    },
    async getSettings() {
      let bookNav = "";
      try {
        const response = await this.$backend("/admin/settings");
        if (response.err === "ok" && response.settings) {
          if (response.settings.USE_DYNAMIC_COVER) {
            this.use_dynamic_cover = response.settings.USE_DYNAMIC_COVER;
          }
          bookNav = response.settings.BOOK_NAV || "";
        }
      } catch (error) {
        console.error("Failed to get settings:", error);
      }
      await this.loadCategories(bookNav);
    },
    // 异步加载分类列表（BOOK_NAV 配置优先，数据库里的分类补充在后面）
    async loadCategories(bookNav) {
      // BOOK_NAV 每行形如「分组=标签1/标签2」，分类下拉只取分组名
      const navCategories = bookNav
        .split("\n")
        .map((line) => {
          const parts = line.split("=");
          return parts[0].trim();
        })
        .filter((c) => c);
      try {
        const response = await this.$backend("/categories?simple=1");
        if (response.err === "ok") {
          const seen = new Set(navCategories);
          const dbCategories = (response.categories || []).map((c) => c.name).filter((c) => c && !seen.has(c));
          this.categories = [...navCategories, ...dbCategories];
        }
      } catch (error) {
        console.error("Failed to load categories:", error);
      }
    },
  },
};
</script>

<style>
.three-lines {
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  line-clamp: 3;
  white-space: normal;
}

.book-edit-trigger {
  cursor: pointer;
}

/* 表格空间不足时 Vuetify 4 会把缺少固有宽度的封面列压到只剩 padding，
   缩略图只剩十几像素；旧版封面列恒为表头声明的 80px（sm 600-839px 为 70px，
   对应 Vuetify 4 断点），封面按 3:4 显示为 48×64（sm 为 38×51）。 */
.admin-books-table tbody td:has(> a > .v-img) {
  min-width: 80px;
}

@media (min-width: 600px) and (max-width: 839.98px) {
  .admin-books-table tbody td:has(> a > .v-img) {
    min-width: 70px;
  }
}

/* 分页栏各项之间留出间隙 */
.admin-books-table .v-data-table-footer {
  gap: 16px;
}

.admin-books-table .v-data-table-footer__items-per-page > span {
  padding-inline-end: 2px !important;
}

.admin-books-top-bar {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 12px;
  padding: 4px 16px 8px;
}

.admin-books-top-bar__per-page {
  display: flex;
  align-items: center;
}

.admin-books-top-bar__per-page > span {
  padding-inline-end: 2px;
  white-space: nowrap;
}

.admin-books-top-bar .v-select {
  flex: 0 0 100px;
  width: 100px;
}

.admin-books-top-bar .v-field__input {
  padding-top: 0 !important;
}

/* 响应式优化 */
@media (max-width: 960px) {
  /* 在中等屏幕以下时，按钮文字可以更紧凑 */
  .v-btn:not(.v-btn--icon) .v-icon {
    margin-right: 4px !important;
  }

  /* 表格在中屏幕上的优化 */
  .v-data-table th {
    font-size: 12px !important;
    padding: 0 8px !important;
  }
}

@media (max-width: 599.98px) {
  /* 在小屏幕上优化按钮间距 */
  .v-card-actions {
    padding: 12px !important;
  }

  /* 按钮在小屏幕上使用更小的尺寸 */
  .v-btn:not(.v-btn--icon) {
    min-width: auto !important;
    padding: 0 12px !important;
  }

  /* 搜索框在小屏幕上占满宽度 */
  .v-text-field {
    width: 100% !important;
  }

  /* 表格在小屏幕上的优化 */
  .v-data-table {
    font-size: 14px !important;
  }

  .v-data-table th,
  .v-data-table td {
    padding: 6px 8px !important;
    font-size: 14px !important;
  }

  /* 表格标题在小屏幕上隐藏或缩短 */
  .v-data-table .text-start {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 100px;
  }

  .v-data-table td:has(.v-img) a {
    display: flex !important;
    justify-content: center !important;
    width: 100% !important;
  }

  /* 隐藏移动端表头（排序/全选），仅保留数据行 */
  .admin-books-table thead tr:has(> th.v-data-table-headers--mobile) {
    display: none !important;
  }

  /* 移动端每个书籍为紧凑居中列表 */
  .admin-books-table tbody tr.v-data-table__tr--mobile {
    display: flex !important;
    flex-direction: column !important;
    align-items: center !important;
    padding-bottom: 12px !important;
    border-bottom: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)) !important;
  }

  .admin-books-table tbody tr.v-data-table__tr--mobile > td {
    display: flex !important;
    justify-content: center !important;
    align-items: center !important;
    width: 100% !important;
    max-width: 100% !important;
    min-height: 20px !important;
    height: auto !important;
    padding: 0 6px !important;
    border-bottom: none !important;
    font-size: 14px !important;
    text-align: center !important;
  }

  .admin-books-table tbody tr.v-data-table__tr--mobile > td.v-data-table__td--select-row {
    display: none !important;
  }

  .admin-books-table tbody tr.v-data-table__tr--mobile .v-data-table__td-title {
    display: none !important;
  }

  .admin-books-table tbody tr.v-data-table__tr--mobile .v-data-table__td-value {
    display: flex !important;
    justify-content: center !important;
    align-items: center !important;
    width: 100% !important;
    text-align: center !important;
    word-break: break-word !important;
  }

  .admin-books-table tbody tr.v-data-table__tr--mobile > td:has(.v-img) {
    min-height: 120px !important;
    height: 120px !important;
    padding: 12px !important;
  }

  .admin-books-table tbody tr.v-data-table__tr--mobile > td:has(.v-img) .v-img {
    width: 90px !important;
    min-width: 90px !important;
    max-width: 90px !important;
    height: 120px !important;
    min-height: 120px !important;
    max-height: 120px !important;
    margin: 0 !important;
  }

  /* 分页栏紧凑化：每页数量、页码、翻页按钮保持在一行 */
  .admin-books-table .v-data-table-footer {
    flex-wrap: nowrap !important;
    justify-content: space-between !important;
    gap: 8px !important;
    padding: 0 2px !important;
  }

  .admin-books-table .v-data-table-footer__items-per-page {
    flex: 0 0 auto !important;
    margin: 0 !important;
    font-size: 0 !important;
  }

  .admin-books-table .v-data-table-footer__items-per-page .v-select {
    flex: 0 0 74px !important;
    width: 74px !important;
    min-width: 74px !important;
    max-width: 74px !important;
    margin: 4px 0 !important;
  }

  .admin-books-table .v-data-table-footer__info {
    display: none !important;
  }

  .admin-books-table .v-data-table-footer__pagination {
    flex: 0 1 auto !important;
    min-width: 0 !important;
    margin: 0 !important;
  }

  .admin-books-table .v-data-table-footer .d-flex.align-center > span {
    flex-shrink: 0 !important;
    white-space: nowrap !important;
  }

  .admin-books-table .v-data-table-footer .v-pagination__item,
  .admin-books-table .v-data-table-footer .v-pagination__first,
  .admin-books-table .v-data-table-footer .v-pagination__prev,
  .admin-books-table .v-data-table-footer .v-pagination__next,
  .admin-books-table .v-data-table-footer .v-pagination__last {
    margin: 0 !important;
  }

  .admin-books-table .v-data-table-footer .v-pagination .v-btn {
    width: 44px !important;
    min-width: 44px !important;
    max-width: 44px !important;
    height: 44px !important;
  }

  .admin-books-table .v-data-table-footer .page-jump-input {
    width: 44px !important;
  }

  .admin-books-top-bar {
    justify-content: flex-start !important;
    gap: 12px !important;
    padding: 4px 16px 8px !important;
  }

  .admin-books-top-bar .v-select {
    flex: 0 0 74px !important;
    width: 74px !important;
    min-width: 74px !important;
    max-width: 74px !important;
    margin: 4px 0 !important;
  }

  .admin-books-top-bar .page-jump-input {
    width: 44px !important;
  }

  /* Chip组件在小屏幕上保持合适大小 */
  .v-chip {
    font-size: 12px !important;
    height: 24px !important;
    padding: 0 8px !important;
  }
}

/* 页码跳转输入框 */
.page-jump-input {
  width: 60px !important;
}
.page-jump-input input {
  text-align: center;
  font-size: 0.75rem !important;
  -moz-appearance: textfield;
}
.page-jump-input .v-field {
  min-height: 28px !important;
}
.page-jump-input input::-webkit-outer-spin-button,
.page-jump-input input::-webkit-inner-spin-button {
  -webkit-appearance: none;
  margin: 0;
}

/* 确保间距工具类正常工作 */
.ga-2 > * {
  margin: 4px !important;
}
.ga-2 > *:first-child {
  margin-left: 0 !important;
}
.ga-2 > *:last-child {
  margin-right: 0 !important;
}

/* 移动端按钮组优化 */
@media (max-width: 599.98px) {
  .admin-books-page .flex-wrap .v-btn {
    margin: 2px !important;
  }

  /* 图标按钮在移动端的间距 */
  .admin-books-page .flex-wrap .v-btn--icon {
    width: 44px !important;
    min-width: 44px !important;
    height: 44px !important;
  }

  .admin-books-page .flex-wrap .v-btn--icon .v-icon {
    width: 24px !important;
    min-width: 24px !important;
    height: 24px !important;
    min-height: 24px !important;
    font-size: 24px !important;
  }
}

@media (max-width: 359.98px) {
  .admin-books-table .v-data-table-footer .v-pagination__first,
  .admin-books-table .v-data-table-footer .v-pagination__last {
    display: none !important;
  }
}

/* 为超宽屏幕优化 */
@media (min-width: 1920px) {
  .v-data-table {
    font-size: 14px !important;
  }
}
</style>
