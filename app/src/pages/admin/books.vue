<template>
    <v-card>
        <v-card-title> {{ $t('admin.books.title') }}</v-card-title>
        <v-card-text> {{ $t('admin.books.description') }} </v-card-text>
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
                        <span v-if="!$vuetify.display.xs">{{ $t('admin.books.refresh') }}</span>
                    </v-btn>
                    <v-menu offset-y>
                        <template v-slot:activator="{ props }">
                            <v-btn
                                :disabled="loading || scraping"
                                color="#2d6d4b"
                                class="flex-shrink-0 white--text"
                                :icon="$vuetify.display.xs"
                                :size="$vuetify.display.xs ? 'small' : undefined"
                                v-bind="props"
                            >
                                <v-icon>mdi-dots-vertical</v-icon>
                                <span v-if="!$vuetify.display.xs">{{ $t('admin.books.batchProcess') }}</span>
                            </v-btn>
                        </template>
                        <v-list>
                            <v-list-item @click="showClearRareTagsDialog">
                                <template #prepend>
                                    <v-icon>mdi-tag-remove-outline</v-icon>
                                </template>
                                <v-list-item-title>{{ $t('admin.books.clearRareTags') }}</v-list-item-title>
                            </v-list-item>
                            <v-list-item @click="showEpubConvertDialog">
                                <template #prepend>
                                    <v-icon>mdi-transfer</v-icon>
                                </template>
                                <v-list-item-title>{{ $t('admin.books.epubConvert') }}</v-list-item-title>
                            </v-list-item>
                            <v-list-item @click="saveMetaToFiles" :disabled="books_selected.length === 0">
                                <template #prepend>
                                    <v-icon>mdi-file-sync</v-icon>
                                </template>
                                <v-list-item-title>{{ $t('admin.books.saveMetaToFile') }}</v-list-item-title>
                            </v-list-item>
                            <v-list-item @click="showUpdateTitleSortDialog">
                                <template #prepend>
                                    <v-icon>mdi-sort-alphabetical-ascending</v-icon>
                                </template>
                                <v-list-item-title>{{ $t('admin.books.updateTitleSort') }}</v-list-item-title>
                            </v-list-item>
                            <v-list-item @click="showExtractCatalogDialog">
                                <template #prepend>
                                    <v-icon>mdi-format-list-bulleted</v-icon>
                                </template>
                                <v-list-item-title>{{ $t('admin.books.extractCatalog') }}</v-list-item-title>
                            </v-list-item>
                            <v-list-item @click="showExtractWordCountDialog">
                                <template #prepend>
                                    <word-count-icon />
                                </template>
                                <v-list-item-title>{{ $t('admin.books.extractWordCount') }}</v-list-item-title>
                            </v-list-item>
                            <v-list-item v-if="aiModuleOn" @click="aiFill" :disabled="books_selected.length === 0">
                                <template #prepend>
                                    <v-icon>mdi-robot</v-icon>
                                </template>
                                <v-list-item-title>{{ $t('admin.books.aiUpdate') }}</v-list-item-title>
                            </v-list-item>
                            <v-list-item v-if="allowFolder" @click="showFolderBatchDialog" :disabled="books_selected.length === 0">
                                <template #prepend>
                                    <v-icon>mdi-folder-outline</v-icon>
                                </template>
                                <v-list-item-title>{{ $t('folder.batchSet') }}</v-list-item-title>
                            </v-list-item>
                            <v-list-item v-if="physicalModuleOn" @click="showExchangeTypeDialog" :disabled="books_selected.length === 0">
                                <template #prepend>
                                    <v-icon>mdi-swap-horizontal</v-icon>
                                </template>
                                <v-list-item-title>{{ $t('admin.books.exchangeType') }}</v-list-item-title>
                            </v-list-item>
                            <v-list-item @click="showClearInvalidItemsDialog">
                                <template #prepend>
                                    <v-icon>mdi-database-remove-outline</v-icon>
                                </template>
                                <v-list-item-title>{{ $t('admin.books.clearInvalidItems') }}</v-list-item-title>
                            </v-list-item>
                            <v-list-item @click="updateAllMeta">
                                <template #prepend>
                                    <v-icon>mdi-book-refresh-outline</v-icon>
                                </template>
                                <v-list-item-title>{{ $t('admin.books.updateAllMeta') }}</v-list-item-title>
                            </v-list-item>
                            <v-list-item :disabled="!use_dynamic_cover" @click="updateWithDynamicCover">
                                <template #prepend>
                                    <v-icon>mdi-image-refresh-outline</v-icon>
                                </template>
                                <v-list-item-title>{{ $t('admin.books.updateAllDynamicCover') }}</v-list-item-title>
                            </v-list-item>
                            <v-list-item :disabled="!use_dynamic_cover" @click="resetDynamicCover">
                                <template #prepend>
                                    <v-icon>mdi-image-refresh-outline</v-icon>
                                </template>
                                <v-list-item-title>{{ $t('admin.books.resetAllDynamicCover') }}</v-list-item-title>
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
                        <span v-if="!$vuetify.display.xs">{{ $t(books_selected.length > 0 ? 'admin.books.autoUpdateSelected' : 'admin.books.autoUpdate') }}</span>
                    </v-btn>
                    <v-btn
                        v-if="!loading && books_selected.length > 0"
                        color="#9f353a"
                        @click="showDeleteSelectedBooksDialog"
                        class="flex-shrink-0 white--text"
                        :icon="$vuetify.display.xs"
                        :size="$vuetify.display.xs ? 'small' : undefined"
                    >
                        <v-icon>mdi-delete</v-icon>
                        <span v-if="!$vuetify.display.xs">{{ $t('admin.books.deleteSelected') }}</span>
                    </v-btn>
                    <v-btn
                        v-if="anyTaskRunning"
                        color="orange darken-4"
                        @click="cancel_dialog = true"
                        class="flex-shrink-0 white--text"
                        :icon="$vuetify.display.xs"
                        :size="$vuetify.display.xs ? 'small' : undefined"
                    >
                        <v-icon>mdi-stop-circle-outline</v-icon>
                        <span v-if="!$vuetify.display.xs">{{ $t('admin.books.cancelTask') }}</span>
                    </v-btn>
                    <v-select
                        v-if="allowPhysicalBooks"
                        density="compact"
                        v-model="book_type_filter"
                        :items="[
                            { text: $t('admin.books.allBooks'), value: -1 },
                            { text: $t('admin.books.bookEBook'), value: 0 },
                            { text: $t('admin.books.bookPhysical'), value: 1 }
                        ]"
                        :label="$t('admin.books.bookTypeFilter')"
                        variant="outlined"
                        hide-details
                        class="flex-shrink-0"
                        style="max-width: 150px; min-width: 100px;"
                    ></v-select>
                    <search-bar
                        v-model="search"
                        :categories="searchCategories"
                        :default-category="searchCategory"
                        :search-fn="doSearch"
                        :label="$t('admin.books.search')"
                        style="min-width: 220px;"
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
            style="opacity: 1;"
            class="mb-4"
        >
            <strong class="white--text">{{ $t('admin.books.scraping') }} {{ progress.count_processed }} / {{ progress.count_total }} ({{ $t('admin.books.failed') }}: {{ progress.count_failed }}, {{ $t('admin.books.skipped') }}: {{ progress.count_skipped }}) ({{ progressPercent }}%)</strong>
        </v-progress-linear>
        <v-progress-linear
            v-if="ai_scraping && ai_progress.count_total > 0"
            :value="aiProgressPercent"
            height="24"
            color="green"
            background-color="green"
            style="opacity: 1;"
            class="mb-4"
        >
            <strong class="white--text">{{ $t('admin.books.aiUpdate') }} {{ ai_progress.count_processed }} / {{ ai_progress.count_total }} ({{ $t('admin.books.failed') }}: {{ ai_progress.count_failed }}, {{ $t('admin.books.skipped') }}: {{ ai_progress.count_skipped }}) ({{ aiProgressPercent }}%)</strong>
        </v-progress-linear>
        <v-data-table-server
            density="compact"
            class="elevation-1 text-body-2 admin-books-table"
            show-select
            v-model="books_selected"
            item-value="id"
            :search="search"
            :headers="responsiveHeaders"
            :items="items"
            v-model:options="options"
            :items-length="total"
            :loading="loading"
            :items-per-page="100"
            :items-per-page-options="[10, 50, 100, 200, 500, 1000]"
            :mobile-breakpoint="600"
        >
            <template v-slot:top>
                <v-data-table-footer
                    class="admin-books-top-footer"
                    :items-per-page-options="[10, 50, 100, 200, 500, 1000]"
                >
                    <template v-slot:prepend>
                        <span v-if="books_selected.length > 0 && !$vuetify.display.xs" class="caption grey--text mx-2">
                            {{ $t('admin.books.selectedCount', { count: books_selected.length }) }}
                        </span>
                        <div class="d-flex align-center" style="gap: 4px;">
                            <v-text-field
                                v-model.number="jumpPage"
                                type="number"
                                :min="1"
                                :max="totalPages"
                                density="compact"
                                hide-details
                                variant="outlined"
                                class="page-jump-input"
                                @keyup.enter="goToPage"
                                @blur="goToPage"
                            ></v-text-field>
                            <span class="text-body-2">/ {{ totalPages }}</span>
                        </div>
                    </template>
                </v-data-table-footer>
            </template>
            <!-- 移动端：用卡片列表替代表格行 -->
            <template v-slot:body.append>
                <tr v-if="$vuetify.display.xs && items.length" class="admin-books-mobile-cards-row">
                    <td class="admin-books-mobile-cards-cell" :colspan="responsiveHeaders.length + 1">
                        <admin-book-card
                            v-for="item in items"
                            :key="'mobile-card-' + item.id"
                            :book="item"
                            @delete="showDeleteBookDialog"
                        />
                    </td>
                </tr>
            </template>
            <template v-slot:item.status="{ item }">
                <v-chip size="small" v-if="item.status == 'ready'" class="success">{{ $t('admin.books.status.ready') }}</v-chip>
                <v-chip size="small" v-else-if="item.status == 'exist'" class="lighten-4">{{ $t('admin.books.status.exist') }}</v-chip>
                <v-chip size="small" v-else-if="item.status == 'imported'" class="primary">{{ $t('admin.books.status.imported') }}</v-chip>
                <v-chip size="small" v-else-if="item.status == 'new'" class="grey">{{ $t('admin.books.status.new') }}</v-chip>
                <v-chip size="small" v-else class="info">{{ item.status }}</v-chip>
            </template>
            <template v-slot:item.img="{ item }">
                <a target="_blank" :href="item.img">
                    <v-img
                        :src="item.thumb"
                        :aspect-ratio="3/4"
                    />
                </a>
            </template>
            <template v-slot:item.id="{ item }">
                <a target="_blank" :href="`/book/${item.id}`">{{ item.id }}</a>
            </template>
            <template v-slot:item.book_type="{ item }">
                <v-chip size="small" :color="item.book_type === 1 ? 'success' : 'primary'">
                    {{ item.book_type === 1 ? $t('admin.books.bookPhysical') : $t('admin.books.bookEBook') }}
                </v-chip>
            </template>
            <template v-slot:item.book_count="{ item }">
                <InlineEditDialog
                    v-model="item.book_count"
                    v-if="item.book_type === 1"
                    :title="$t('admin.books.editCount')"
                    :confirm-text="$t('admin.books.save')"
                    :dismiss-label="$t('admin.books.cancel')"
                    @save="save(item, 'book_count')"
                >
                    <span>{{ item.book_count || 0 }}</span>
                    <template v-slot:input="{ value, updateValue }">
                        <div class="mt-4 text-h6">{{ $t('admin.books.editCount') }}</div>
                        <v-text-field
                            :model-value="value"
                            @update:model-value="updateValue($event === '' ? '' : Number($event))"
                            :label="$t('admin.books.bookCount')"
                            type="number"
                            min="0"
                            max="100"
                            :rules="[v => v >= 0 && v <= 100 || $t('admin.books.bookCountRule')]"
                            counter
                        ></v-text-field>
                    </template>
                </InlineEditDialog>
                <span v-else>-</span>
            </template>
            <template v-slot:item.title="{ item }">
                <InlineEditDialog v-model="item.title" :title="$t('admin.books.header.title')" :confirm-text="$t('admin.books.save')" :dismiss-label="$t('admin.books.cancel')" @save="save(item, 'title')">
                    <span class="three-lines" style="max-width: 200px; min-width: 120px; ">{{ item.title }}</span>
                    <template v-slot:input="{ value, updateValue }">
                        <div class="mt-4 text-h6">{{ $t('admin.books.editField') }}</div>
                        <v-textarea :model-value="value" @update:model-value="updateValue" :label="$t('admin.books.header.title')" style="min-width: 400px" counter></v-textarea>
                    </template>
                </InlineEditDialog>
            </template>

            <template v-slot:item.author="{ item }">
                <InlineEditDialog v-model="item.authors" :title="$t('admin.books.header.author')" :confirm-text="$t('admin.books.save')" :dismiss-label="$t('admin.books.cancel')" @save="save(item, 'authors')">
                    <span class="three-lines" style="max-width: 200px" v-if="item.authors">{{ item.authors.join("/") }}</span>
                    <span v-else> - </span>
                    <template v-slot:input="{ value, updateValue }">
                        <!-- AUTHORS -->
                        <div class="mt-4 text-h6">{{ $t('admin.books.editField') }}</div>
                        <v-combobox
                            :model-value="value"
                            @update:model-value="updateValue"
                            :items="value"
                            :label="$t('admin.books.header.author')"
                            v-model:search="tag_input"
                            hide-selected
                            multiple
                            small-chips
                        >
                            <template v-slot:no-data>
                                <v-list-item>
                                    <span v-if="!tag_input">{{ $t('admin.books.authorInputHint') }}</span>
                                    <div v-else>
                                        <span class="subheading">{{ $t('admin.books.addAuthor') }}</span>
                                        <v-chip color="green lighten-3" label size="small" rounded> {{ tag_input }} </v-chip>
                                    </div>
                                </v-list-item>
                            </template>
                            <!-- tag chip & close -->
                            <template v-slot:chip="{ props, item }">
                                <v-chip v-bind="props" color="green-lighten-3" label size="small">
                                    {{ item }}
                                </v-chip>
                            </template>
                        </v-combobox>
                    </template>
                </InlineEditDialog>
            </template>

            <template v-slot:item.rating="{ item }">
                <InlineEditDialog v-model="item.rating" :title="$t('admin.books.editRating')" :confirm-text="$t('admin.books.save')" :dismiss-label="$t('admin.books.cancel')" @save="save(item, 'rating')">
                    <span v-if="item.rating">{{ toStars(item.rating) }} {{ $t('admin.books.ratingStarSuffix') }}</span>
                    <span v-else> - </span>
                    <template v-slot:input="{ value, updateValue }">
                        <div class="mt-4 text-h6">{{ $t('admin.books.editRating') }}</div>
                        <v-rating :label="$t('admin.books.header.rating')" :model-value="toStars(value)" @update:model-value="updateValue(fromStars($event))"
                                  color="yellow-accent-4" length="5" density="compact" @click.capture="onRatingClick($event, item)"></v-rating>
                    </template>
                </InlineEditDialog>
            </template>

            <template v-slot:item.category="{ item }">
                <InlineEditDialog v-model="item.category" :title="$t('admin.books.editCategory')" :confirm-text="$t('admin.books.save')" :dismiss-label="$t('admin.books.cancel')" @save="save(item, 'category')">
                    <span v-if="item.category != null">{{ item.category || $t('admin.books.uncategorized') }}</span>
                    <span v-else> - </span>
                    <template v-slot:input="{ value, updateValue }">
                        <div class="mt-4 text-h6">{{ $t('admin.books.editCategory') }}</div>
                        <v-select :items="categories" :model-value="value" @update:model-value="updateValue" color="yellow-accent-4" density="compact"></v-select>
                    </template>
                </InlineEditDialog>
            </template>

            <template v-slot:item.folder="{ item }">
                <InlineEditDialog v-model="item.folder" :title="$t('folder.edit')" :confirm-text="$t('admin.books.save')" :dismiss-label="$t('admin.books.cancel')" @save="saveFolder(item)">
                    <span v-if="item.folder != null">{{ item.folder || '-' }}</span>
                    <span v-else> - </span>
                    <template v-slot:input="{ value, updateValue }">
                        <div class="mt-4 text-h6">{{ $t('folder.edit') }}</div>
                        <FolderEditor :model-value="value" @update:model-value="updateValue" density="compact" autofocus style="min-width: 280px;" />
                    </template>
                </InlineEditDialog>
            </template>

            <template v-slot:item.language="{ item }">
                <InlineEditDialog v-model="item.languages" :title="$t('admin.books.editLanguage')" :confirm-text="$t('admin.books.save')" :dismiss-label="$t('admin.books.cancel')" @save="save(item, 'languages')">
                    <span v-if="item.languages != null">{{ languageOptions.find(l => l.code === item.languages)?.name || item.languages }}</span>
                    <span v-else> - </span>
                    <template v-slot:input="{ value, updateValue }">
                        <div class="mt-4 text-h6">{{ $t('admin.books.editLanguage') }}</div>
                        <v-select :items="languageOptions" item-title="name" item-value="code" :model-value="value" @update:model-value="updateValue" color="yellow-accent-4" density="compact"></v-select>
                    </template>
                </InlineEditDialog>
            </template>

            <template v-slot:item.series="{ item }">
                <InlineEditDialog
                    v-model="item.series"
                    :title="$t('admin.books.header.series')"
                    :confirm-text="$t('admin.books.save')"
                    :dismiss-label="$t('admin.books.cancel')"
                    @save="save(item, 'series')"
                >
                    <span v-if="item.series != null" class="three-lines" style="max-width: 110px; min-width: 60px; ">{{ item.series }}</span>
                    <span v-else> - </span>
                    <template v-slot:input="{ value, updateValue }">
                        <div class="mt-4 text-h6">{{ $t('admin.books.editField') }}</div>
                        <v-text-field :model-value="value" @update:model-value="updateValue" :label="$t('admin.books.header.series')" counter></v-text-field>
                    </template>
                </InlineEditDialog>
            </template>

            <template v-slot:item.publisher="{ item }">
                <InlineEditDialog
                    v-model="item.publisher"
                    :title="$t('admin.books.header.publisher')"
                    :confirm-text="$t('admin.books.save')"
                    :dismiss-label="$t('admin.books.cancel')"
                    @save="save(item, 'publisher')"
                >
                    <span v-if="item.publisher != null" class="three-lines" style="max-width: 110px; min-width: 60px; ">{{ item.publisher }}</span>
                    <span v-else> - </span>
                    <template v-slot:input="{ value, updateValue }">
                        <div class="mt-4 text-h6">{{ $t('admin.books.editField') }}</div>
                        <v-text-field :model-value="value" @update:model-value="updateValue" :label="$t('admin.books.header.publisher')" counter></v-text-field>
                    </template>
                </InlineEditDialog>
            </template>

            <template v-slot:item.tags="{ item }">
                <InlineEditDialog v-model="item.tags" :title="$t('admin.books.tagsLabel')" :confirm-text="$t('admin.books.save')" :dismiss-label="$t('admin.books.cancel')" @save="save(item, 'tags')">
                    <span style="width: 200px" class="three-lines" v-if="item.tags">{{ item.tags.join("/") }}</span>
                    <span v-else> - </span>
                    <template v-slot:input="{ value, updateValue }">
                        <!-- TAGS -->
                        <div class="mt-4 text-h6">{{ $t('admin.books.editField') }}</div>
                        <v-combobox
                            :model-value="value"
                            @update:model-value="updateValue"
                            :items="value"
                            :label="$t('admin.books.tagsLabel')"
                            v-model:search="tag_input"
                            hide-selected
                            multiple
                            small-chips
                        >
                            <template v-slot:no-data>
                                <v-list-item>
                                    <span v-if="!tag_input">{{ $t('admin.books.tagInputHint') }}</span>
                                    <div v-else>
                                        <span class="subheading">{{ $t('admin.books.addTag') }}</span>
                                        <v-chip color="green lighten-3" label size="small" rounded> {{ tag_input }} </v-chip>
                                    </div>
                                </v-list-item>
                            </template>
                            <!-- tag chip & close -->
                            <template v-slot:chip="{ props, item }">
                                <v-chip v-bind="props" color="green-lighten-3" label size="small">
                                    {{ item }}
                                </v-chip>
                            </template>
                        </v-combobox>
                    </template>
                </InlineEditDialog>
            </template>

            <template v-slot:item.comments="{ item }">
                <InlineEditDialog v-model="item.comments" :title="$t('admin.books.header.comments')" :confirm-text="$t('admin.books.save')" :dismiss-label="$t('admin.books.cancel')" @save="save(item, 'comments')">
                    <span :title="item.comments" style="width: 300px" class="three-lines">{{ item.comments.substr(0, 80) }}</span>
                    <template v-slot:input="{ value, updateValue }">
                        <div class="mt-4 text-h6">{{ $t('admin.books.editField') }}</div>
                        <v-textarea :model-value="value" @update:model-value="updateValue" :label="$t('admin.books.header.comments')"></v-textarea>
                    </template>
                </InlineEditDialog>
            </template>

            <template v-slot:item.actions="{ item }">
                <v-btn
                    color="#9f353a"
                    class="white--text"
                    :size="!$vuetify.display.xs ? 'small' : undefined"
                    @click="showDeleteBookDialog(item)"
                >
                    <v-icon :size="!$vuetify.display.xs ? 'small' : undefined">mdi-delete</v-icon>
                    <span >{{ $t('admin.books.deleteBook') }}</span>
                </v-btn>
            </template>
            <template v-slot:footer.prepend>
                <div class="d-flex align-center" style="gap: 4px;">
                    <v-text-field
                        v-model.number="jumpPage"
                        type="number"
                        :min="1"
                        :max="totalPages"
                        density="compact"
                        hide-details
                        variant="outlined"
                        class="page-jump-input"
                        @keyup.enter="goToPage"
                        @blur="goToPage"
                    ></v-text-field>
                    <span class="text-body-2">/ {{ totalPages }}</span>
                </div>
            </template>
        </v-data-table-server>

        <!-- 小浮窗提醒 -->
        <v-snackbar v-model="snack" top :timeout="3000" :color="snackColor">
            {{ snackText }}

            <template v-slot:actions="{ props }">
                <v-btn v-bind="props" variant="text" @click="snack = false"> {{ $t('admin.books.close') }} </v-btn>
            </template>
        </v-snackbar>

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
                {{ $t('admin.books.reminder.descriptionSelected') }}
            </p>
            <p v-else>
                {{ $t('admin.books.reminder.description') }}
            </p>
            <p> {{ $t('admin.books.reminder.rule1') }} </p>
            <p> {{ $t('admin.books.reminder.rule2') }} </p>
            <p> {{ $t('admin.books.reminder.rule3') }} </p>
            <p> {{ $t('admin.books.reminder.estimate', { minutes: auto_fill_mins }) }} </p>
        </AppDialog>

        <!-- 取消任务确认对话框 -->
        <AppDialog
            v-model="cancel_dialog"
            type="confirm"
            :title="$t('admin.books.reminderTitle')"
            color="orange darken-4"
            confirm-dark
            width="500"
            transition="dialog-bottom-transition"
            :dismiss-label="$t('admin.books.cancel')"
            :confirm-text="$t('admin.books.cancelTask')"
            @confirm="cancelFillTasks"
        >
            <p> {{ $t('admin.books.cancelTaskConfirm') }} </p>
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
            <p>{{ $t('folder.batchHint', { count: books_selected.length }) }}</p>
            <FolderEditor v-if="folder_batch_dialog" v-model="folder_batch_value" @valid-change="folder_batch_valid = $event" />
        </AppDialog>

        <!-- 图书类型互转确认对话框 -->
        <AppDialog
            v-model="exchange_type_dialog"
            type="confirm"
            :title="$t('admin.books.reminderTitle')"
            color="orange darken-4"
            confirm-dark
            width="500"
            transition="dialog-bottom-transition"
            :dismiss-label="$t('admin.books.cancel')"
            :confirm-text="$t('admin.books.execute')"
            @confirm="exchangeBookType"
        >
            <p> {{ $t('admin.books.exchangeTypeConfirm') }} </p>
        </AppDialog>

        <!-- 清理稀少标签确认对话框 -->
        <AppDialog
            v-model="clear_rare_tags_dialog"
            type="confirm"
            :title="$t('admin.books.reminderTitle')"
            color="orange darken-4"
            confirm-dark
            width="500"
            transition="dialog-bottom-transition"
            :dismiss-label="$t('admin.books.cancel')"
            :confirm-text="$t('admin.books.execute')"
            @confirm="clearRareTags"
        >
            <p> {{ $t('admin.books.clearRareTagsConfirm') }} </p>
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
                {{ $t('admin.books.epubConvertSelectedConfirm', { count: books_selected.length }) }}
            </p>
            <p v-else>
                {{ $t('admin.books.epubConvertAllConfirm') }}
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
                {{ $t('admin.books.updateTitleSortSelectedConfirm', { count: books_selected.length }) }}
            </p>
            <p v-else>
                {{ $t('admin.books.updateTitleSortAllConfirm') }}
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
                {{ $t('admin.books.extractCatalogSelectedConfirm', { count: books_selected.length }) }}
            </p>
            <p v-else>
                {{ $t('admin.books.extractCatalogAllConfirm') }}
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
                {{ $t('admin.books.extractWordCountSelectedConfirm', { count: books_selected.length }) }}
            </p>
            <p v-else>
                {{ $t('admin.books.extractWordCountAllConfirm') }}
            </p>
        </AppDialog>

        <!-- 清理无效记录确认对话框 -->
        <AppDialog
            v-model="clear_invalid_items_dialog"
            type="confirm"
            :title="$t('admin.books.reminderTitle')"
            color="orange darken-4"
            confirm-dark
            width="500"
            transition="dialog-bottom-transition"
            :dismiss-label="$t('admin.books.cancel')"
            :confirm-text="$t('admin.books.execute')"
            @confirm="clearInvalidItems"
        >
            <p>{{ $t('admin.books.clearInvalidItemsConfirm') }}</p>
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
            <p>{{ $t('admin.books.deleteBookConfirm') }}</p>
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
            <p>{{ $t('admin.books.deleteSelectedBooksConfirm', { count: books_selected.length }) }}</p>
        </AppDialog>

</v-card>
</template>

<script>
import { languageOptions } from "~/utils/languageCodes";
import { toStars, fromStars } from "~/utils/rating";
import SearchBar from "~/components/SearchBar.vue";
import WordCountIcon from "~/components/WordCountIcon.vue";
import AdminBookCard from "~/components/AdminBookCard.vue";

export default {
    components: { SearchBar, WordCountIcon, AdminBookCard },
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
        folder_batch_value: '',
        folder_batch_valid: true,
        folder_batch_saving: false,
        book_pending_delete: null,
        adding_book: false,
        jumpPage: 1,
        books_selected: [],
        tag_input: null,
        search: "",
        apiSearch: "",
        searchCategory: "title",
        searchCategories: [
            { value: 'title',      label: 'appHeader.searchTitle' },
            { value: 'title_sort', label: 'appHeader.searchTitleSort' },
            { value: 'author',     label: 'appHeader.searchAuthor' },
            { value: 'isbn',       label: 'appHeader.searchISBN' },
            { value: 'comments',   label: 'appHeader.searchComments' },
            { value: 'tags',       label: 'appHeader.searchTags' },
            { value: 'series',     label: 'appHeader.searchSeries' },
            { value: 'all',        label: 'appHeader.searchAll' },
        ],
        book_type_filter: -1,
        items: [],
        total: 0,
        loading: false,
        scraping: false,
        ai_scraping: false,
        options: { sortBy: [{ key: "id", order: "desc" }] },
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
        'options.page'(val) {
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
        totalPages() {
            const { itemsPerPage = 100 } = this.options;
            if (itemsPerPage <= 0) return 1;
            return Math.ceil(this.total / itemsPerPage) || 1;
        },
        auto_fill_mins: function() {
            const selectedCount = this.books_selected.length > 0 ? this.books_selected.length : this.total;
            if (selectedCount > 0) {
                return Math.floor(selectedCount / 60) + 1;
            }
            return Math.floor(this.total/60) + 1;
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
        responsiveHeaders: function() {
            // 根据屏幕宽度返回不同的headers配置
            if (this.$vuetify.display.xs) {
                // 超小屏幕（手机）：显示封面、ID、书名、作者、分类和操作
                return [
                    { title: this.$t('admin.books.header.cover'), sortable: false, key: "img", width: "40px" },
                    { title: this.$t('admin.books.header.id'), sortable: true, key: "id", width: "50px" },
                    { title: this.$t('admin.books.header.title'), sortable: true, key: "title" },
                    { title: this.$t('admin.books.header.author'), sortable: true, key: "author", width: "80px" },
                    { title: this.$t('admin.books.header.category'), sortable: false, key: "category", width: "70px" },
                    { title: this.$t('admin.books.header.actions'), sortable: false, key: "actions", width: "60px" },
                ];
            } else if (this.$vuetify.display.sm) {
                // 小屏幕（平板）：显示核心信息（含分类）
                return [
                    { title: this.$t('admin.books.header.cover'), sortable: false, key: "img", width: "70px" },
                    { title: this.$t('admin.books.header.id'), sortable: true, key: "id", width: "60px" },
                    ...(this.allowPhysicalBooks ? [{ title: this.$t('admin.books.header.type'), sortable: false, key: "book_type", width: "70px" }] : []),
                    { title: this.$t('admin.books.header.title'), sortable: true, key: "title" },
                    { title: this.$t('admin.books.header.author'), sortable: true, key: "author", width: "100px" },
                    { title: this.$t('admin.books.header.category'), sortable: false, key: "category", width: "80px" },
                    { title: this.$t('admin.books.header.actions'), sortable: false, key: "actions", width: "80px" },
                ];
            } else {
                // 中等屏幕及以上：显示所有列
                return this.headers;
            }
        },
        headers: function() {
            return [
                { title: this.$t('admin.books.header.cover'), sortable: false, key: "img", width: "80px" },
                { title: this.$t('admin.books.header.id'), sortable: true, key: "id", width: "80px" },
                ...(this.allowPhysicalBooks ? [{ title: this.$t('admin.books.header.type'), sortable: false, key: "book_type", width: "80px" }] : []),
                ...(this.allowPhysicalBooks ? [{ title: this.$t('admin.books.header.count'), sortable: false, key: "book_count", width: "70px" }] : []),
                { title: this.$t('admin.books.header.title'), sortable: true, key: "title" },
                { title: this.$t('admin.books.header.author'), sortable: true, key: "author", width: "100px" },
                { title: this.$t('admin.books.header.category'), sortable: false, key: "category", width: "80px" },
                ...(this.allowFolder ? [{ title: this.$t('folder.header'), sortable: false, key: "folder", width: "100px" }] : []),
                { title: this.$t('admin.books.header.language'), sortable: false, key: "language", width: "60px" },
                { title: this.$t('admin.books.header.series'), sortable: false, key: "series", width: "80px" },
                { title: this.$t('admin.books.header.rating'), sortable: false, key: "rating", width: "60px" },
                { title: this.$t('admin.books.header.publisher'), sortable: false, key: "publisher" },
                { title: this.$t('admin.books.header.tags'), sortable: true, key: "tags", width: "100px" },
                { title: this.$t('admin.books.header.comments'), sortable: true, key: "comments" },
                { title: this.$t('admin.books.header.actions'), sortable: false, key: "actions" },
            ];
        }
    },
    methods: {
        toStars,
        fromStars,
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
            const desc = sortItem && typeof sortItem === "object"
                ? sortItem.order === "desc"
                : this.options.sortDesc;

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
            this.apiSearch = fullQuery || '';
            this.getDataFromApi();
        },

        // 通用方法：获取选中书籍的ID列表
        getSelectedBookIds() {
            if (this.books_selected.length == 0) {
                this.$alert("info", this.$t("admin.books.noSelectedBook"));
                return null;
            }
            return this.books_selected.map((book) => book.id);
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
                body: JSON.stringify({"idlist": bookIds}),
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
            this.folder_batch_value = '';
            this.folder_batch_dialog = true;
        },

        saveFolder(book) {
            this.$backend(`/book/${book.id}/folder`, {
                method: 'POST',
                body: JSON.stringify({ folder: book.folder || '' }),
            }).then((rsp) => {
                if (rsp.err !== 'ok') {
                    this.$alert('error', rsp.msg || this.$t('folder.invalid'));
                    this.getDataFromApi();
                }
            });
        },

        setFolderBatch() {
            this.folder_batch_saving = true;
            this.$backend('/book/folder', {
                method: 'POST',
                body: JSON.stringify({ ids: this.books_selected.map((book) => book.id), folder: this.folder_batch_value }),
            }).then((rsp) => {
                if (this.handleApiResponse(rsp)) {
                    this.folder_batch_dialog = false;
                    this.books_selected = [];
                    this.getDataFromApi();
                }
            }).finally(() => {
                this.folder_batch_saving = false;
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
                body.idlist = this.books_selected.map((book) => book.id);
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
                body.idlist = this.books_selected.map((book) => book.id);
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
                body.idlist = this.books_selected.map((book) => book.id);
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
                body.idlist = this.books_selected.map((book) => book.id);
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
                body: JSON.stringify({"idlist": bookIds}),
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
                body: JSON.stringify({"idlist": bookIds}),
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
                body: JSON.stringify({"idlist": idlist || "all"}),
            })
            .then((rsp) => {
                this.meta_dialog = false;
                if (rsp.err != "ok") {
                    this.$alert("error", rsp.msg);
                    return;
                }
                this.$alert("success", rsp.msg);
                // Start checking status
                this.checkCurrentState();
                setTimeout(() => this.checkCurrentState(), 1000);
            })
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
                requests.push(this.$backend("/admin/book/fill", {
                    method: "POST",
                    body: JSON.stringify({ cancel: true }),
                }));
            }
            if (this.ai_scraping) {
                requests.push(this.$backend("/admin/book/aifill", {
                    method: "POST",
                    body: JSON.stringify({ cancel: true }),
                }));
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
            const index = icons.findIndex(el => el === event.target || el.contains(event.target));
            if (toStars(item.rating) !== 1 || index !== 0) return;
            event.stopPropagation();
            item.rating = 0;
        },
        save(book, field) {
            var edit = {};
            edit[field] = book[field];
            // If books_selected is more than 1 means batch update
            if (this.books_selected.length > 1) {
                edit['ids'] = this.books_selected.map((book) => book.id);
            }
            this.saving = true;
            this.$backend("/book/" + book.id + "/edit", {
                method: "POST",
                body: JSON.stringify(edit),
            }).then((rsp) => {
                if (this.handleApiResponse(rsp)) {
                    // Update the updated books in the response
                    if (this.books_selected.length > 1 && rsp.books?.length > 0) {
                        this.books_selected.forEach((book) => {
                            if (rsp.books.includes(book.id)) {
                                book[field] = edit[field];
                            }
                        });
                    }
                }
            });
        },
        checkStatusInLoop(url, callback) {
            setTimeout(() => {
                this.$backend(url)
                    .then((rsp) => {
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
                    })
            }, 2000);
        },
        checkCurrentState() {
            if (this.scraping) return;
            this.$backend("/admin/book/fill", {
                method: "GET",
            })
            .then((rsp) => {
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
            })
        },
        checkAIState() {
            if (!this.aiModuleOn || this.ai_scraping) return;
            this.$backend("/admin/book/aifill", {
                method: "GET",
            })
            .then((rsp) => {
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
            })
        },
        async getSettings() {
            let bookNav = '';
            try {
                const response = await this.$backend('/admin/settings');
                if (response.err === 'ok' && response.settings) {
                    if (response.settings.USE_DYNAMIC_COVER) {
                        this.use_dynamic_cover = response.settings.USE_DYNAMIC_COVER;
                    }
                    bookNav = response.settings.BOOK_NAV || '';
                }
            } catch (error) {
                console.error('Failed to get settings:', error);
            }
            await this.loadCategories(bookNav);
        },
        // 异步加载分类列表（BOOK_NAV 配置优先，数据库里的分类补充在后面）
        async loadCategories(bookNav) {
            // BOOK_NAV 每行形如「分组=标签1/标签2」，分类下拉只取分组名
            const navCategories = bookNav.split('\n').map(line => {
                const parts = line.split('=');
                return parts[0].trim();
            }).filter(c => c);
            try {
                const response = await this.$backend('/categories?simple=1');
                if (response.err === 'ok') {
                    const seen = new Set(navCategories);
                    const dbCategories = (response.categories || []).map(c => c.name).filter(c => c && !seen.has(c));
                    this.categories = [...navCategories, ...dbCategories];
                }
            } catch (error) {
                console.error('Failed to load categories:', error);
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

/* 响应式优化 */
@media (max-width: 960px) {
    /* 在中等屏幕以下时，按钮文字可以更紧凑 */
    .v-btn .v-icon {
        margin-right: 4px !important;
    }

    /* 表格在中屏幕上的优化 */
    .v-data-table th {
        font-size: 12px !important;
        padding: 0 8px !important;
    }
}

@media (max-width: 600px) {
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

    /* 确保图片单元格也有合适的宽度和右对齐 - 桌面端表格 */
    .v-data-table td:has(.v-image):not(.admin-books-mobile-cards-cell) {
        width: 100% !important;
        min-width: 40px !important;
        padding: 6px !important;
    }

    /* 确保图片链接也是右对齐的 - 桌面端表格 */
    .v-data-table td:has(.v-image):not(.admin-books-mobile-cards-cell) a {
        display: flex !important;
        justify-content: flex-end !important;
        width: 100% !important;
    }

    /* 移动端改用卡片列表：隐藏 Vuetify 默认的表头与逐条表格行 */
    .v-data-table-header-mobile,
    .v-data-table__mobile-table-row {
        display: none !important;
    }

    /* 卡片列表所在的单元格 */
    .admin-books-mobile-cards-row > td {
        padding: 8px 8px 0 !important;
        border-bottom: none !important;
    }

    /* 分页栏紧凑化：每页数量、页码、翻页按钮保持在一行 */
    .admin-books-table .v-data-table-footer {
        flex-wrap: nowrap !important;
        padding: 0 2px !important;
    }

    .admin-books-table .v-data-table-footer__items-per-page {
        flex: 0 0 auto !important;
        margin: 0 !important;
        font-size: 0 !important;
    }

    .admin-books-table .v-data-table-footer__items-per-page .v-select {
        flex: 0 0 62px !important;
        width: 62px !important;
        min-width: 62px !important;
        max-width: 62px !important;
        margin: 4px 2px !important;
    }

    .admin-books-table .v-data-table-footer__pagination {
        flex: 0 1 auto !important;
        min-width: 0 !important;
        margin: 0 2px !important;
    }

    .admin-books-table .v-data-table-footer .v-btn--icon {
        width: 30px !important;
        height: 30px !important;
    }

    .admin-books-table .v-data-table-footer .page-jump-input {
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
.page-jump-input .v-input__slot {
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
@media (max-width: 599px) {
    .flex-wrap .v-btn {
        margin: 2px !important;
        min-width: 36px !important;
    }

    /* 图标按钮在移动端的间距 */
    .v-btn--icon {
        width: 36px !important;
        height: 36px !important;
    }
}

/* 为超宽屏幕优化 */
@media (min-width: 1920px) {
    .v-data-table {
        font-size: 14px !important;
    }
}
</style>
