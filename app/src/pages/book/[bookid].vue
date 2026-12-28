<template>
  <div>
    <v-row align="start">
      <v-col cols="12">
        <MyNexusChatDialog
          v-if="aiModuleOn"
          :open="mynexusChatOpen"
          @update:open="mynexusChatOpen = $event"
          :book="book"
          @unavailable="onMyNexusUnavailable"
        />
        <v-dialog v-model="dialog_converting" persistent width="460">
          <v-card class="dialog-border">
            <div style="height: 16px"></div>
            <v-card-text class="d-flex align-center">
              <v-progress-circular
                indeterminate
                color="primary"
                class="mr-3"
              ></v-progress-circular>
              <span>{{
                $t(
                  converting_format === "txt"
                    ? "book.parseringPleaseWait"
                    : "book.convertingPleaseWait",
                )
              }}</span>
            </v-card-text>
            <v-card-actions class="justify-center">
              <v-btn
                color=""
                variant="text"
                @click="cancelConvertingDialog()"
                >{{ $t("common.cancel") }}</v-btn
              >
            </v-card-actions>
          </v-card>
        </v-dialog>

        <AppDialog
          v-if="audioModuleOn"
          v-model="dialog_epub2audio"
          type="action"
          :title="$t('book.convertToAudio')"
          color="primary"
          confirm-dark
          width="380"
          :confirm-text="$t('common.start')"
          @confirm="generateAudio()"
        >
          <p
            v-if="audios.status === AUDIO_STATUS.FAILED"
            class="audio-error-text"
          >
            {{ $t("book.conversionFailed") }} <br />
            {{
              audios.progress && audios.progress.error_message
                ? audios.progress.error_message
                : $t("book.defaultFailedReason")
            }}
          </p>
          <p style="margin: 16px 0 10px 0">
            {{ $t("book.convertToAudioNote") }}
          </p>
          <v-select
            style="margin-top: 3px"
            :items="voice_options"
            variant="outlined"
            density="compact"
            v-model="voice_name"
            :label="$t('book.chooseVoice')"
            item-title="display_name"
            item-value="voice_name"
            required
          >
            <template #selection="{ item }">
              {{ item.display_name }}
            </template>
            <template #item="{ props, item }">
              <v-list-item v-bind="props">
                <template #title>
                  <span style="font-size: 15px">{{ item.display_name }}</span>
                </template>
                <template #append>
                  <v-btn
                    icon
                    size="small"
                    @click.stop="playSampleVoice(item)"
                    :loading="playing_sample === item.voice_name"
                    variant="text"
                  >
                    <v-icon>mdi-play</v-icon>
                  </v-btn>
                </template>
              </v-list-item>
            </template>
          </v-select>
        </AppDialog>

        <AudioListDialog
          v-if="audioModuleOn"
          :open="dialog_audiolist"
          @update:open="dialog_audiolist = $event"
          :audios="audios"
          :audio-status="AUDIO_STATUS"
          @stop-sample-audio="stopCurrentAudio"
          @clear-conversion="clearConversion"
          @generate-audio="generateAudio"
        />

        <BookDownloadDialog
          ref="downloadDialog"
          :book="book"
          :has-readable-format="readFormats.length > 0"
        />

        <BookReferDialog v-model="dialog_refer" :book="book" />

        <v-card v-if="!dialog_refer" class="book-toolbar-card neu-card">
          <v-toolbar flat density="compact" class="book-detail-toolbar">
            <v-row class="book-toolbar-row align-center">
              <v-col cols="auto" class="book-toolbar-left d-flex align-center">
                <v-btn
                  v-if="!tiny && canGoBack"
                  icon
                  :aria-label="$t('common.back')"
                  @click="$router.back()"
                  variant="text"
                >
                  <v-icon>mdi-arrow-left-circle</v-icon>
                </v-btn>
              </v-col>
              <v-col
                cols="auto"
                class="book-toolbar-right d-flex align-center ml-auto"
              >
                <template v-if="book.is_owner">

                  <ReadingTimeBackfillDialog
                    ref="reading_time_backfill"
                    @saved="onReadingTimeSaved"
                  />
                  <EpubAnnotationMergeDialog
                    v-if="canInlineEpub"
                    ref="epub_annotation_merge"
                    @done="onInlineEpubWritten"
                  />
                  <EpubBottleDialog
                    v-if="canInlineEpub"
                    ref="epub_bottles"
                    @done="onInlineEpubWritten"
                  />
                  <BookShareDialog
                    v-if="isAdmin && shareLinkEnabled"
                    v-model="dialog_book_share"
                    :book="book"
                    @changed="onShareChanged"
                  />
                  <BookAssociationsDialog
                    v-model="dialog_associations"
                    :book="book"
                    :default-category="associationDefaultCategory"
                    :can-edit="!!book.is_owner"
                    @changed="onAssociationsChanged"
                  />
                </template>
              </v-col>
            </v-row>
          </v-toolbar>
          <v-row>
            <v-col class="mx-auto" cols="8" sm="4">
              <div
                style="position: relative; display: inline-block; width: 100%"
              >
                <v-img
                  class="book-img book-cover-img"
                  :src="book.img"
                  :aspect-ratio="11 / 15"
                  max-height="500px"
                ></v-img>
                <div
                  v-if="
                    book.state &&
                    book.state.read_state === READING_STATE.FINISHED
                  "
                  class="finished-mark"
                >
                  <img
                    src="/icons/done.svg"
                    :alt="$t('readingState.finished')"
                    :title="$t('readingState.finished')"
                  />
                </div>
              </div>
              <div
                v-if="book.reading_stats && book.reading_stats.length"
                class="reading-stats-block"
              >
                <div
                  v-for="stat in book.reading_stats"
                  :key="stat.format"
                  class="reading-stats-row"
                >
                  <span class="reading-stats-item">
                    <v-icon size="x-small"
                      >mdi-book-open-page-variant-outline</v-icon
                    >
                    {{ stat.format.toUpperCase() }}
                  </span>
                  <span
                    v-if="book.state && book.state.read_state === 0"
                    class="reading-stats-item"
                  >
                    <v-icon size="x-small">mdi-chart-donut</v-icon>
                    {{ formatReadingProgress(stat) }}
                  </span>
                  <span class="reading-stats-item">
                    <v-icon size="x-small">mdi-clock-outline</v-icon>
                    {{ formatReadingDuration(stat.total_seconds) }}
                  </span>
                  <span
                    v-if="stat.state === 1 && stat.finish_time"
                    class="reading-stats-item"
                  >
                    <v-icon size="x-small">mdi-check-circle-outline</v-icon>
                    {{ formatReadingDate(stat.finish_time) }}
                  </span>
                  <span v-else-if="stat.start_time" class="reading-stats-item">
                    <v-icon size="x-small">mdi-flag-outline</v-icon>
                    {{ formatReadingDate(stat.start_time) }}
                  </span>
                </div>
              </div>
            </v-col>
            <v-col cols="12" sm="8">
              <v-card-text class="pt-0 px-3 px-sm-4">
                <p class="text-h4 mb-0 book-title">
                  {{ book.title }}
                </p>
                  <div class="title-actions">
                    <v-icon
                      v-if="isAdmin && shareLinkEnabled && book.shared"
                      color="teal"
                      @click="dialog_book_share = true"
                      class="ml-1"
                      :title="$t('share.sharedBadge')"
                    >
                      mdi-cloud
                    </v-icon>
                    <v-tooltip location="bottom">
                      <template v-slot:activator="{ props }">
                        <v-btn
                          icon
                          size="small"
                          class="ml-2"
                          @click="toggleFavorite"
                          :loading="favoriteLoading"
                          :color="isFavorite ? 'red' : 'grey'"
                          v-bind="props"
                          variant="text"
                          :aria-label="$t('book.favoriteAction')"
                          :aria-pressed="isFavorite ? 'true' : 'false'"
                        >
                          <v-icon size="24">
                            {{ isFavorite ? "mdi-heart" : "mdi-heart-outline" }}
                          </v-icon>
                        </v-btn>
                      </template>
                      <span>{{ $t("readingState.favoriteHint") }}</span>
                    </v-tooltip>
                    <v-tooltip v-if="canSubmitReview" location="bottom">
                      <template v-slot:activator="{ props }">
                        <v-btn
                          icon
                          size="small"
                          class="ml-1"
                          @click="openReviewDialog"
                          :color="hasOwnReview ? 'primary' : 'grey'"
                          v-bind="props"
                          variant="text"
                          :aria-label="$t('book.reviewAction')"
                          :aria-pressed="hasOwnReview ? 'true' : 'false'"
                        >
                          <v-icon size="24">
                            {{
                              hasOwnReview
                                ? "mdi-thumb-up"
                                : "mdi-thumb-up-outline"
                            }}
                          </v-icon>
                        </v-btn>
                      </template>
                      <span>{{ $t("book.reviewHint") }}</span>
                    </v-tooltip>
                    <v-tooltip location="bottom">
                      <template v-slot:activator="{ props }">
                        <v-btn
                          icon
                          size="small"
                          class="ml-1"
                          @click="toggleWants"
                          :loading="wantsLoading"
                          :color="isWants ? 'orange' : 'grey'"
                          v-bind="props"
                          variant="text"
                          :aria-label="$t('book.wantsAction')"
                          :aria-pressed="isWants ? 'true' : 'false'"
                        >
                          <v-icon size="24">
                            {{
                              isWants
                                ? "mdi-bookmark-plus"
                                : "mdi-bookmark-plus-outline"
                            }}
                          </v-icon>
                        </v-btn>
                      </template>
                      <span>{{ $t("readingState.wantsHint") }}</span>
                    </v-tooltip>
                    <BookListQuickAddMenu
                      v-if="
                        $store.state.user?.is_login && sharedReadingModuleOn
                      "
                      :book-id="book.id"
                    >
                      <template #activator="{ props, containsBook }">
                        <v-tooltip location="bottom">
                          <template #activator="{ props: tooltipProps }">
                            <v-btn
                              icon
                              size="small"
                              class="ml-1"
                              :color="containsBook ? 'primary' : 'grey'"
                              :aria-label="$t('booklist.addToBooklist')"
                              v-bind="mergeActivatorProps(props, tooltipProps)"
                              variant="text"
                            >
                              <v-icon size="24">mdi-playlist-plus</v-icon>
                            </v-btn>
                          </template>
                          <span>{{ $t("booklist.addToBooklist") }}</span>
                        </v-tooltip>
                      </template>
                    </BookListQuickAddMenu>
                    <v-tooltip v-if="book.sole" location="bottom">
                      <template v-slot:activator="{ props }">
                        <v-icon
                          v-bind="props"
                          size="24"
                          class="ml-2 sole-indicator"
                          :color="book.sole ? 'red' : 'green'"
                          role="img"
                          :aria-label="$t('book.soledBooks')"
                        >
                          {{ book.sole ? "mdi-earth-off" : "mdi-earth" }}
                        </v-icon>
                      </template>
                      <span>{{ $t("book.soledBooks") }}</span>
                    </v-tooltip>
                  </div>
                  <div class="book-detail-columns">
                    <div class="book-detail-main">
                      <div v-if="book.rating" class="book-rating-row">
                        <v-rating
                          :model-value="toStars(book.rating)"
                          color="yellow-accent-4"
                          length="5"
                          readonly
                          density="compact"
                          size="small"
                        ></v-rating>
                      </div>
                      <div class="authors-container book-chip-flat">
                        <template
                          v-for="(author, index) in book.authors.slice(0, 5)"
                          :key="'author-' + index"
                        >
                          <div class="author-item">
                            <nuxt-link
                              v-if="showUserInfo"
                              :to="{ path: '/author', query: { name: author } }"
                              style="text-decoration: none"
                            >
                              <v-img
                                :src="authorAvatarUrl(author)"
                                alt="author-avatar"
                                class="author-avatar"
                                cover
                              ></v-img>
                            </nuxt-link>
                            <v-tooltip location="bottom">
                              <template v-slot:activator="{ props }">
                                <v-chip
                                  v-bind="props"
                                  rounded
                                  size="small"
                                  color="#006400"
                                  :to="{ path: '/author', query: { name: author } }"
                                  class="text-white"
                                >
                                  <v-icon v-if="!showUserInfo"
                                    >mdi-account-badge-outline</v-icon
                                  >
                                  {{ author }}
                                </v-chip>
                              </template>
                              <span>{{ $t("book.authors") }}</span>
                            </v-tooltip>
                          </div>
                        </template>
                        <template
                          v-for="(translator, index) in book.translators.slice(
                            0,
                            2,
                          )"
                          :key="'translator-' + index"
                        >
                          <div class="author-item">
                            <nuxt-link
                              v-if="showUserInfo"
                              :to="{ path: '/author', query: { name: translator } }"
                              style="text-decoration: none"
                            >
                              <v-img
                                :src="authorAvatarUrl(translator)"
                                alt="author-avatar"
                                class="author-avatar"
                                cover
                              ></v-img>
                            </nuxt-link>
                            <v-tooltip location="bottom">
                              <template v-slot:activator="{ props }">
                                <v-chip
                                  v-bind="props"
                                  rounded
                                  size="small"
                                  color="indigo"
                                  :to="{
                                    path: '/author',
                                    query: { name: translator },
                                  }"
                                  class="text-white"
                                >
                                  {{ translator }}
                                </v-chip>
                              </template>
                              <span>{{ $t("book.translators") }}</span>
                            </v-tooltip>
                          </div>
                        </template>
                      </div>
                      <div class="book-action-group book-chip-flat">
                        <div class="book-action-group-label">
                          {{ $t("book.usageActions") }}
                        </div>
                        <div class="book-usage-actions">
                          <div class="read-action-group d-inline-flex align-center">
                            <v-chip
                              rounded
                              color="primary"
                              class="text-white"
                              :class="{
                                'read-chip-grouped':
                                  needsReadFormatChoice && !readBlocked,
                              }"
                              :disabled="read_pending"
                              :aria-disabled="readBlocked ? 'true' : 'false'"
                              :href="readBlocked ? undefined : readHref"
                              :target="readBlocked ? undefined : '_blank'"
                              :aria-busy="read_pending ? 'true' : 'false'"
                              tabindex="0"
                              @click="onReadClick($event, defaultReadFormat)"
                            >
                              <v-progress-circular
                                v-if="read_pending"
                                indeterminate
                                size="16"
                                width="2"
                                class="mr-2"
                              ></v-progress-circular>
                              <v-icon v-else start
                                >mdi-book-open-blank-variant</v-icon
                              >
                              {{ $t("book.read") }}
                            </v-chip>
                            <v-menu
                              v-if="needsReadFormatChoice && !readBlocked"
                              location="bottom start"
                            >
                              <template v-slot:activator="{ props }">
                                <v-chip
                                  rounded
                                  color="primary"
                                  class="text-white read-format-chip"
                                  role="button"
                                  tabindex="0"
                                  :disabled="read_pending"
                                  :aria-label="$t('book.chooseReadFormat')"
                                  v-bind="props"
                                >
                                  <v-icon>mdi-dots-vertical</v-icon>
                                </v-chip>
                              </template>
                              <v-list density="compact">
                                <v-list-item
                                  v-for="fmt in extraReadFormats"
                                  :key="fmt.key"
                                  :href="fmt.href"
                                  target="_blank"
                                  @click="onReadClick($event, fmt)"
                                >
                                  <v-list-item-title>{{
                                    fmt.label
                                  }}</v-list-item-title>
                                </v-list-item>
                              </v-list>
                            </v-menu>
                          </div>
                          <v-chip
                            v-if="audioModuleOn"
                            rounded
                            color="primary"
                            class="text-white"
                            role="button"
                            tabindex="0"
                            :disabled="!hasEBooks && !(audios && audios.count > 0)"
                            :aria-label="$t('book.convertToAudio')"
                            @click="switchToAudioPlayer"
                            @keydown.enter.prevent="switchToAudioPlayer"
                            @keydown.space.prevent="switchToAudioPlayer"
                          >
                            <v-icon start>{{
                              audios.status === AUDIO_STATUS.FAILED
                                ? "mdi-alert-circle"
                                : "mdi-playlist-music"
                            }}</v-icon>
                            {{ $t("book.convertToAudio") }}
                            <span
                              v-if="
                                audios.status === AUDIO_STATUS.PROCESSING &&
                                audios.progress &&
                                audios.progress.converted_chapters !== undefined
                              "
                              class="ml-1"
                            >
                              ({{ audios.progress.converted_chapters }}/{{
                                audios.progress.total_chapters
                              }})
                            </span>
                            <span
                              v-if="
                                audios.status === AUDIO_STATUS.CONVERTED &&
                                audios.count > 0
                              "
                              class="ml-1"
                            >
                              ({{ audios.count }})
                            </span>
                          </v-chip>
                          <v-chip
                            v-if="hasDownloadableFiles"
                            rounded
                            color="primary"
                            class="text-white"
                            role="button"
                            tabindex="0"
                            @click="downloadBook"
                            @keydown.enter.prevent="downloadBook"
                            @keydown.space.prevent="downloadBook"
                          >
                            <v-icon start>mdi-download</v-icon>
                            {{ $t("book.downloadBook") }}
                          </v-chip>
                          <v-chip
                            v-if="hasCompatibleFormats"
                            rounded
                            variant="outlined"
                            color="primary"
                            role="button"
                            tabindex="0"
                            @click="dialog_send_to_device = true"
                            @keydown.enter.prevent="dialog_send_to_device = true"
                            @keydown.space.prevent="dialog_send_to_device = true"
                          >
                            <v-icon start>mdi-devices</v-icon>
                            {{ $t("book.sendToDevice") }}
                          </v-chip>
                          <v-chip
                            rounded
                            variant="outlined"
                            color="primary"
                            role="button"
                            tabindex="0"
                            @click="handleReadingStateChange"
                            @keydown.enter.prevent="handleReadingStateChange"
                            @keydown.space.prevent="handleReadingStateChange"
                            :disabled="readingStateLoading"
                          >
                            <v-progress-circular
                              v-if="readingStateLoading"
                              indeterminate
                              size="14"
                              width="2"
                              class="mr-1"
                            ></v-progress-circular>
                            <v-icon v-else start>mdi-rotate-orbit</v-icon>
                            {{ readingStateButtonText }}
                          </v-chip>
                          <v-chip
                            v-if="mynexusEnabled && book.ai_companion_available"
                            rounded
                            variant="outlined"
                            color="primary"
                            role="button"
                            tabindex="0"
                            :disabled="mynexusChecking"
                            @click="openMyNexusChat"
                            @keydown.enter.prevent="openMyNexusChat"
                            @keydown.space.prevent="openMyNexusChat"
                          >
                            <v-progress-circular
                              v-if="mynexusChecking"
                              indeterminate
                              size="16"
                              width="2"
                              class="mr-1"
                            ></v-progress-circular>
                            <v-icon v-else start>mdi-forum-outline</v-icon>
                            {{ $t("book.mynexusCompanion") }}
                          </v-chip>
                        </div>
                        <div
                          v-if="readBlocked"
                          class="read-blocked-hint text-caption"
                        >
                          <span>{{ readBlockedReason }}</span>
                          <nuxt-link
                            v-if="readNeedLogin"
                            to="/login"
                            class="read-login-link"
                          >
                            {{ $t("book.goLogin") }}
                          </nuxt-link>
                        </div>
                      </div>
                      <div
                        v-if="book.is_owner"
                        class="book-action-group book-manage-group book-chip-flat"
                      >
                        <div class="book-action-group-label">
                          {{ $t("book.manageActions") }}
                        </div>
                        <div class="book-manage-actions">
                          <v-chip
                            rounded
                            variant="flat"
                            color="grey-darken-2"
                            class="text-white"
                            :to="'/book/' + book.id + '/edit'"
                            :aria-label="$t('common.edit')"
                          >
                            <v-icon start>mdi-application-cog</v-icon>
                            {{ $t("book.editBookInfo") }}
                          </v-chip>
                          <v-menu :close-on-content-click="false">
                            <template v-slot:activator="{ props }">
                              <v-chip
                                rounded
                                variant="flat"
                                color="grey-darken-2"
                                class="text-white"
                                role="button"
                                tabindex="0"
                                v-bind="props"
                              >
                                <v-icon start>mdi-tune</v-icon>
                                {{ $t("book.process") }}
                              </v-chip>
                            </template>
                            <v-list min-width="220" density="compact">
                              <v-list-item
                                @click="saveMetaToFile"
                                :disabled="!hasMetaWritableFormat"
                              >
                                <v-icon>mdi-file-sync</v-icon>
                                {{ $t("book.saveMetaToFile") }}
                              </v-list-item>
                              <v-list-item
                                @click="$refs.adminDialogs.addStampToCover()"
                                :disabled="!hasEpubAzw3 || !stamp_enabled"
                              >
                                <v-icon
                                  >mdi-picture-in-picture-bottom-right-outline</v-icon
                                >
                                {{ $t("book.addStampToCover") }}
                              </v-list-item>
                              <v-list-item
                                @click="$refs.adminDialogs.openSetCover()"
                              >
                                <v-icon>mdi-image</v-icon>
                                {{ $t("book.setCover") }}
                              </v-list-item>
                              <v-list-item @click="generateCover">
                                <v-icon>mdi-panorama-variant-outline</v-icon>
                                {{ $t("book.generateCover") }}
                              </v-list-item>
                              <v-list-item @click="cropCover">
                                <v-icon>mdi-crop-free</v-icon>
                                {{ $t("book.cropCover") }}
                              </v-list-item>
                              <v-divider></v-divider>
                              <v-list-item
                                @click="$refs.formatDialogs.openConvert()"
                                :disabled="!hasEBooks"
                              >
                                <v-icon>mdi-swap-horizontal</v-icon>
                                {{ $t("book.convert") }}
                              </v-list-item>
                              <v-list-item
                                @click="$refs.formatDialogs.openSeparate()"
                                :disabled="book.files.length <= 1"
                              >
                                <v-icon>mdi-content-copy</v-icon>
                                {{ $t("book.seperate") }}
                              </v-list-item>
                              <v-list-item
                                @click="$refs.formatDialogs.openUploadFormat()"
                                :disabled="
                                  book.book_type === this.BOOK_TYPE.PHYSICAL
                                "
                              >
                                <v-icon>mdi-file-upload-outline</v-icon>
                                {{ $t("book.uploadNewFormat") }}
                              </v-list-item>
                              <v-list-item
                                class="text-error"
                                @click="$refs.formatDialogs.openDeleteFormat()"
                                :disabled="book.files.length <= 1"
                              >
                                <v-icon>mdi-file-document-remove-outline</v-icon>
                                {{ $t("book.deleteFormat") }}
                              </v-list-item>
                              <v-divider></v-divider>
                              <v-list-item
                                @click="extractCatalog"
                                :disabled="
                                  !hasCatalogFormats || catalog_extracting
                                "
                              >
                                <v-icon>mdi-format-list-bulleted</v-icon>
                                {{ $t("book.extractCatalog") }}
                              </v-list-item>
                              <v-list-item
                                v-if="canInlineEpub"
                                @click="openAnnotationMerge"
                              >
                                <v-icon>mdi-merge</v-icon>
                                {{ $t("book.epubMergeMenu") }}
                              </v-list-item>
                              <v-list-item
                                v-if="canInlineEpub"
                                @click="openBottles"
                              >
                                <v-icon>mdi-bottle-tonic-outline</v-icon>
                                {{ $t("book.epubBottleMenu") }}
                              </v-list-item>
                            </v-list>
                          </v-menu>
                          <v-menu :close-on-content-click="false">
                            <template v-slot:activator="{ props }">
                              <v-chip
                                rounded
                                variant="flat"
                                color="grey-darken-2"
                                class="text-white"
                                role="button"
                                tabindex="0"
                                v-bind="props"
                              >
                                <v-icon start>mdi-cog-outline</v-icon>
                                {{ $t("book.manage") }}
                              </v-chip>
                            </template>
                            <v-list min-width="220" density="compact">
                              <v-list-item @click="dialog_refer = true">
                                <v-icon>mdi-apps</v-icon>
                                {{ $t("book.updateInfoFromInternet") }}
                              </v-list-item>
                              <v-list-item @click="updateTags">
                                <v-icon>mdi-bookmark-plus</v-icon>
                                {{ $t("book.updateTags") }}
                              </v-list-item>
                              <v-list-item @click="setSole">
                                <v-icon>{{
                                  book.sole ? "mdi-earth-off" : "mdi-earth"
                                }}</v-icon>
                                {{
                                  book.sole
                                    ? $t("book.setPublic")
                                    : $t("book.setSole")
                                }}
                              </v-list-item>
                              <v-list-item
                                @click="extractWordCount"
                                :disabled="
                                  !hasWordCountFormats || word_count_extracting
                                "
                              >
                                <word-count-icon />
                                {{ $t("book.extractWordCount") }}
                              </v-list-item>
                              <v-list-item
                                v-if="physicalModuleOn"
                                @click="exchangeBookType"
                              >
                                <v-icon>mdi-swap-horizontal-bold</v-icon>
                                {{
                                  book.book_type == this.BOOK_TYPE.PHYSICAL
                                    ? $t("book.exchangeToEbook")
                                    : $t("book.exchangeToPhysical")
                                }}
                              </v-list-item>
                              <v-divider></v-divider>
                              <v-list-item
                                v-if="$store.state.user?.is_login"
                                @click="openEmailDialog"
                                :disabled="!hasCompatibleEmailFormats"
                              >
                                <v-icon>mdi-email-send</v-icon>
                                {{ $t("book.shareToEmail") }}
                              </v-list-item>
                              <v-list-item
                                v-if="isAdmin && shareLinkEnabled"
                                @click="dialog_book_share = true"
                              >
                                <v-icon>mdi-cloud-outline</v-icon>
                                {{
                                  book.shared
                                    ? $t("share.manageShare")
                                    : $t("share.createShare")
                                }}
                              </v-list-item>
                              <v-list-item
                                v-if="sharedReadingModuleOn"
                                @click="$refs.adminDialogs.generateShareCard()"
                                :disabled="!hasEBooks"
                              >
                                <v-icon>mdi-card-bulleted-outline</v-icon>
                                {{ $t("book.generateShareCard") }}
                              </v-list-item>
                              <v-list-item @click="dialog_associations = true">
                                <v-icon>mdi-book-multiple</v-icon>
                                {{ $t("book.association.menu") }}
                              </v-list-item>
                              <v-divider></v-divider>
                              <v-list-item
                                @click="openReadingTimeBackfill"
                                :disabled="!hasEBooks"
                              >
                                <v-icon>mdi-timer-plus-outline</v-icon>
                                {{ $t("book.readingTimeBackfill") }}
                              </v-list-item>
                              <v-list-item
                                class="text-error"
                                @click="$refs.adminDialogs.openReset()"
                              >
                                <v-icon>mdi-apps</v-icon>
                                {{ $t("book.resetInfo") }}
                              </v-list-item>
                              <v-list-item
                                class="text-error"
                                @click="$refs.adminDialogs.openDeleteBook()"
                              >
                                <v-icon>mdi-delete-forever</v-icon>
                                {{ $t("book.deleteBook") }}
                              </v-list-item>
                            </v-list>
                          </v-menu>
                          <v-tooltip location="bottom">
                            <template v-slot:activator="{ props }">
                              <v-btn
                                icon
                                variant="text"
                                class="book-actions-toggle"
                                v-bind="props"
                                :aria-expanded="
                                  manageActionsExpanded ? 'true' : 'false'
                                "
                                aria-controls="book-manage-actions"
                                :aria-label="
                                  manageActionsExpanded
                                    ? $t('book.collapseManageActions')
                                    : $t('book.expandManageActions')
                                "
                                @click="toggleManageActions"
                              >
                                <v-icon>{{
                                  manageActionsExpanded
                                    ? "mdi-chevron-up-circle"
                                    : "mdi-chevron-down-circle"
                                }}</v-icon>
                              </v-btn>
                            </template>
                            <span>{{
                              manageActionsExpanded
                                ? $t("book.collapseManageActions")
                                : $t("book.expandManageActions")
                            }}</span>
                          </v-tooltip>
                        </div>
                        <v-expand-transition v-if="book.is_owner">
                          <div
                            v-show="manageActionsExpanded"
                            id="book-manage-actions"
                          >
                            <div class="book-manage-actions book-chip-flat">
                              <v-menu
                                :close-on-content-click="false"
                                v-model="categoryMenu"
                                content-class="mt-category-menu"
                              >
                                <template v-slot:activator="{ props }">
                                  <v-chip
                                    rounded
                                    color="green-darken-3"
                                    class="text-white"
                                    v-bind="props"
                                    role="button"
                                    tabindex="0"
                                    :disabled="categories.length === 0"
                                  >
                                    <v-icon>mdi-shape</v-icon>
                                    {{ $t("book.category") }} :
                                    {{ book.category || $t("message.unclassified") }}
                                    <v-icon color="white" class="ml-1"
                                      >mdi-pencil</v-icon
                                    >
                                  </v-chip>
                                </template>
                                <v-card>
                                  <v-autocomplete
                                    v-model="categorySelect"
                                    :items="categories"
                                    density="compact"
                                    autofocus
                                    hide-details
                                    clearable
                                    style="min-width: 220px; font-size: 14px"
                                    @update:model-value="onCategorySelected"
                                    item-title="text"
                                  >
                                    <template v-slot:item="{ item, props }">
                                      <v-list-item v-bind="props" :title="null">
                                        <v-list-item-title
                                          :class="
                                            item === $t('book.clearCategory')
                                              ? 'text-red'
                                              : ''
                                          "
                                          >{{ item }}</v-list-item-title
                                        >
                                      </v-list-item>
                                    </template>
                                  </v-autocomplete>
                                </v-card>
                              </v-menu>
                              <v-chip
                                rounded
                                color="blue-darken-2"
                                class="text-white chip-my-2px"
                                v-if="hasEBooks && audioModuleOn"
                                role="button"
                                tabindex="0"
                                @click="switchAudioDialog"
                                @keydown.enter.prevent="switchAudioDialog"
                                @keydown.space.prevent="switchAudioDialog"
                              >
                                <v-icon start>mdi-playlist-music</v-icon>
                                {{ $t("book.audioBookConversion") }}
                              </v-chip>
                            </div>
                            <div
                              v-if="hasSecondaryManageActions"
                              class="book-manage-actions"
                            >
                              <v-chip
                                v-if="aiModuleOn"
                                rounded
                                color="indigo"
                                class="text-white chip-my-2px"
                                role="button"
                                tabindex="0"
                                @click="aiFillBook"
                                @keydown.enter.prevent="aiFillBook"
                                @keydown.space.prevent="aiFillBook"
                                :loading="ai_filling"
                              >
                                <v-icon start>mdi-robot</v-icon>
                                {{ $t("book.aiUpdate") }}
                              </v-chip>
                              <v-chip
                                v-if="isAdmin && mynexusEnabled && !book.ai_companion_available"
                                rounded
                                color="deep-purple"
                                class="text-white chip-my-2px"
                                role="button"
                                tabindex="0"
                                :disabled="!mynexusHasSupportedFormat || mynexusRequesting || mynexusIsActive"
                                :title="
                                  mynexusHasSupportedFormat
                                    ? ''
                                    : $t('book.mynexusUnsupportedFormat')
                                "
                                @click="startMyNexusAnalysis"
                                @keydown.enter.prevent="startMyNexusAnalysis"
                                @keydown.space.prevent="startMyNexusAnalysis"
                              >
                                <v-progress-circular
                                  v-if="mynexusRequesting"
                                  indeterminate
                                  size="16"
                                  width="2"
                                  class="mr-1"
                                ></v-progress-circular>
                                <v-icon v-else start>mdi-book-search</v-icon>
                                {{ $t("book.mynexusAnalyze") }}
                              </v-chip>
                              <v-chip
                                v-if="isAdmin && shareLinkEnabled && book.shared"
                                rounded
                                color="#006400"
                                class="text-white chip-my-2px"
                                role="button"
                                tabindex="0"
                                @click="dialog_book_share = true"
                                @keydown.enter.prevent="dialog_book_share = true"
                                @keydown.space.prevent="dialog_book_share = true"
                              >
                                <v-icon start>mdi-cloud-outline</v-icon>
                                {{ $t("share.manageShare") }}
                              </v-chip>
                              <v-menu
                                v-if="folderEnabled"
                                :close-on-content-click="false"
                                v-model="folderMenu"
                                @update:model-value="onFolderMenuToggle"
                              >
                                <template v-slot:activator="{ props }">
                                  <v-chip
                                    rounded
                                    color="amber-darken-3"
                                    class="text-black"
                                    v-bind="props"
                                    role="button"
                                    tabindex="0"
                                  >
                                    <v-icon>mdi-folder-outline</v-icon>
                                    {{ $t("folder.label") }} :
                                    {{ book.folder || $t("folder.unset") }}
                                    <v-icon color="white" class="ml-1"
                                      >mdi-pencil</v-icon
                                    >
                                  </v-chip>
                                </template>
                                <v-card
                                  class="pa-3"
                                  style="min-width: 300px; max-width: 420px"
                                >
                                  <FolderEditor
                                    v-if="folderMenu"
                                    v-model="folderDraft"
                                    density="compact"
                                    autofocus
                                    @valid-change="folderValid = $event"
                                  />
                                  <div class="d-flex justify-center mt-3">
                                    <v-btn
                                      color="primary"
                                      size="small"
                                      :disabled="!folderValid"
                                      :loading="folderSaving"
                                      @click="saveFolder"
                                      >{{ $t("folder.save") }}</v-btn
                                    >
                                  </div>
                                </v-card>
                              </v-menu>
                            </div>
                          </div>
                        </v-expand-transition>
                      </div>
                    </div>
                    <div class="book-detail-meta">
                      <div class="book-meta-info">
                        <span
                          v-if="
                            physicalModuleOn &&
                            book.book_type == this.BOOK_TYPE.PHYSICAL
                          "
                        >
                          <v-chip
                            rounded
                            size="small"
                            color="indigo"
                            class="text-white"
                          >
                            <v-icon>mdi-bookshelf</v-icon
                            >{{ $t("book.bookPhysical") }}
                          </v-chip>
                        </span>
                        <span
                          v-if="
                            physicalModuleOn &&
                            book.book_type == this.BOOK_TYPE.PHYSICAL
                          "
                          >{{ $t("book.bookCount") }}: {{ book.book_count }}</span
                        >
                        <span
                          v-if="
                            physicalModuleOn &&
                            book.book_type == this.BOOK_TYPE.PHYSICAL
                          "
                        >
                          , {{ $t("book.location") }}:
                          <span v-if="!editing_location">
                            {{ book.location || "*" }}
                            <v-icon size="small" @click="startEditLocation"
                              >mdi-pencil</v-icon
                            >
                          </span>
                          <v-text-field
                            v-else
                            v-model="location_input"
                            autofocus
                            density="compact"
                            hide-details
                            single-line
                            maxlength="20"
                            style="display: inline-flex; width: 120px"
                            @keyup.enter="confirmEditLocation"
                            @blur="cancelEditLocation"
                          ></v-text-field>
                        </span>
                        <template
                          v-for="(file, index) in book.files.slice(0, 3)"
                          :key="'file-size-' + index"
                        >
                          <span class="text-medium-emphasis font-weight-bold"
                            >{{ "&nbsp;&nbsp;" }}[{{ file.format }} -
                            {{
                              file.size >= 1048576
                                ? parseInt(file.size / 1048576) + "MB"
                                : parseInt(file.size / 1024) + "KB"
                            }}]</span
                          >
                        </template>
                      </div>
                      <span class="text-medium-emphasis">
                        {{ book.collector }} @ {{ book.timestamp }}</span
                      >
                      <!-- 阅读信息：在读/收藏/推荐人数，三项都为 0 时组件本身不渲染 -->
                      <book-social-info
                        :book-id="book.id"
                        :state-text="readingStateText"
                        :state-icon="readingStateIcon"
                        :word-count-text="wordCountText"
                        ref="socialInfo"
                      ></book-social-info>
                    <div
                      class="tag-chips book-meta-chips book-chip-flat"
                      style="margin-top: 5px"
                    >
                      <v-chip
                        v-if="book.languages"
                        variant="flat"
                        rounded
                        size="small"
                        color="#006400"
                        class="text-white"
                      >
                        <v-icon>mdi-web</v-icon>
                        {{ $t("book.languages") }} :
                        {{ languageName(book.languages) }}
                      </v-chip>
                      <v-chip
                        v-if="book.ext_link"
                        variant="flat"
                        rounded
                        size="small"
                        color="indigo"
                        :href="book.ext_link"
                        target="_blank"
                        rel="noopener noreferrer"
                        class="text-white"
                      >
                        <v-icon start>mdi-link-variant</v-icon>
                        {{ $t("book.ext_link") }}
                      </v-chip>
                      <v-chip
                        v-if="book.publisher"
                        variant="flat"
                        rounded
                        size="small"
                        color="indigo"
                        :to="'/publisher/' + encodeURIComponent(book.publisher)"
                        class="text-white"
                      >
                        <v-icon>mdi-account-group</v-icon>
                        {{ $t("book.publisher") }}：{{ book.publisher }}({{
                          pub_year
                        }})
                      </v-chip>
                      <v-chip
                        variant="flat"
                        rounded
                        size="small"
                        color="indigo"
                        v-if="book.series"
                        :to="{
                          path: '/series',
                          query: { name: encodeURIComponent(book.series) },
                        }"
                        class="text-white"
                      >
                        <v-icon>mdi-compass</v-icon>
                        {{ $t("book.series") }}: {{ book.series }}
                        {{
                          book.series_index ? "(#" + book.series_index + ")" : ""
                        }}
                      </v-chip>
                      <v-chip
                        variant="flat"
                        rounded
                        size="small"
                        color="grey-darken-2"
                        v-if="book.isbn"
                        class="text-white"
                      >
                        <v-icon>mdi-barcode</v-icon>
                        ISBN：{{ book.isbn }}
                      </v-chip>
                    </div>
                    <div
                      v-if="book.category || displayTags.length > 0"
                      class="tag-chips book-tags-row book-chip-flat"
                      style="margin-top: 5px"
                    >
                      <v-chip
                        v-if="book.category"
                        variant="flat"
                        rounded
                        size="small"
                        color="green-darken-3"
                        class="text-white"
                      >
                        <v-icon>mdi-shape</v-icon>
                        {{ $t("book.category") }} : {{ book.category }}
                      </v-chip>
                      <v-chip
                        v-for="tag in displayTags"
                        :key="'tag-' + tag"
                        variant="flat"
                        rounded
                        size="small"
                        color="grey-darken-2"
                        :to="{
                          path: '/tag',
                          query: { name: encodeURIComponent(tag) },
                        }"
                        class="text-white"
                      >
                        <v-icon>mdi-tag</v-icon>
                        {{ tag }}
                      </v-chip>
                    </div>
                    </div>
                  </div>
              </v-card-text>
              <v-card-text
                v-if="isAdmin && aiModuleOn && book.mynexus_error"
                class="pt-0 text-error"
              >
                {{ book.mynexus_error }}
              </v-card-text>
              <v-card-text
                v-if="
                  isAdmin &&
                  mynexusEnabled &&
                  (mynexusIsActive || mynexusStatus === 'failed')
                "
                class="pt-0"
              >
                <div class="d-flex align-center mb-2">
                  <v-icon
                    size="small"
                    class="mr-2"
                    :color="mynexusStatus === 'failed' ? 'error' : 'primary'"
                    >mdi-book-search</v-icon
                  >
                  <span>{{ mynexusStatusLabel }}</span>
                </div>
                <v-progress-linear
                  v-if="mynexusIsActive"
                  :value="
                    (book.mynexus_analysis && book.mynexus_analysis.progress) ||
                    0
                  "
                  color="primary"
                  height="6"
                ></v-progress-linear>
                <div
                  v-if="
                    mynexusStatus === 'failed' &&
                    book.mynexus_analysis &&
                    book.mynexus_analysis.error_msg
                  "
                  class="text-error mt-2"
                >
                  {{ book.mynexus_analysis.error_msg }}
                </div>
              </v-card-text>
              <v-card-text>
                <div v-if="book.ai_reading_guide" class="mynexus-section-tabs">
                  <button
                    type="button"
                    :class="{ active: mynexusDescriptionTab === 'description' }"
                    @click="mynexusDescriptionTab = 'description'"
                  >
                    {{ $t("book.mynexusDescriptionTab") }}
                  </button>
                  <button
                    type="button"
                    :class="{ active: mynexusDescriptionTab === 'guide' }"
                    @click="mynexusDescriptionTab = 'guide'"
                  >
                    {{ $t("book.mynexusGuideTab") }}
                  </button>
                </div>
                <template
                  v-if="
                    mynexusDescriptionTab === 'guide' && book.ai_reading_guide
                  "
                >
                  <client-only>
                    <MyNexusMarkdown
                      class="mynexus-reading-guide"
                      :content="book.ai_reading_guide"
                    />
                  </client-only>
                </template>
                <template v-else>
                  <p v-if="book.comments" v-html="book.comments"></p>
                  <p v-else>{{ $t("book.clickToViewDetails") }}</p>
                </template>
              </v-card-text>
              <v-card-text v-if="book.catalog" class="pt-0">
                <div
                  class="catalog-toggle"
                  @click="catalogExpanded = !catalogExpanded"
                >
                  <v-icon size="small">{{
                    catalogExpanded ? "mdi-chevron-down" : "mdi-chevron-right"
                  }}</v-icon>
                  <span class="ml-1">{{ $t("book.catalogInfo") }}</span>
                </div>
                <v-expand-transition>
                  <div v-if="catalogExpanded" class="catalog-content">
                    <div
                      v-for="(line, index) in catalogLines"
                      :key="index"
                      :style="{ paddingLeft: line.depth * 16 + 'px' }"
                    >
                      {{ line.title }}
                    </div>
                  </div>
                </v-expand-transition>
              </v-card-text>
            </v-col>
          </v-row>
        </v-card>
      </v-col>
    </v-row>

    <!-- 评论：一人一条，当前用户置顶，管理员可隐藏，见 plan/Social_Reading_Plan.md §2.4c -->
    <book-review-list
      v-if="canReview && hasReviews"
      :book-id="book.id"
      :is-admin="isAdmin"
      :has-own-review="hasOwnReview"
      :can-submit="canSubmitReview"
      ref="reviewList"
      @edit="openReviewDialog"
      @add="openReviewDialog"
    ></book-review-list>
    <book-review-dialog
      v-if="canSubmitReview"
      v-model="reviewDialogOpen"
      :book-id="book.id"
      @saved="onReviewSaved"
    ></book-review-dialog>

    <BookRelatedLists ref="relatedLists" :book="book" />

    <!-- AI更新加载浮层 -->
    <v-overlay :model-value="ai_filling" z-index="9999">
      <div class="text-center">
        <v-progress-circular
          indeterminate
          color="white"
          size="64"
        ></v-progress-circular>
        <p class="mt-4 text-white text-h6">{{ $t("book.aiUpdating") }}</p>
      </div>
    </v-overlay>

    <!-- MyNexus 解析结果失效，询问是否重新解读 -->
    <AppDialog
      v-if="aiModuleOn"
      v-model="dialog_mynexus_reanalyze"
      type="confirm"
      :title="$t('book.mynexusCompanion')"
      icon="mdi-alert-circle-outline"
      color="deep-purple"
      confirm-dark
      width="500"
      :confirm-text="$t('book.mynexusReanalyze')"
      :confirm-loading="mynexusRequesting"
      @confirm="confirmMyNexusReanalyze"
    >
      <p>{{ $t("book.mynexusRemoteMissing") }}</p>
    </AppDialog>

    <SendToDeviceDialog
      :open="dialog_send_to_device"
      @update:open="dialog_send_to_device = $event"
      :devices="devices"
      :selected-format="selectedFormat"
      :sending="sending_to_device"
      @confirm="sendToDevice"
      @dismiss="dialog_send_to_device = false"
    />

    <SendToEmailDialog
      ref="sendToEmailDialog"
      :open="dialog_send_to_email"
      @update:open="dialog_send_to_email = $event"
      :compatible-files="compatibleEmailFormatFiles"
      :sending="sending_to_email"
      :last-share-email="$store.state.user?.last_share_email || ''"
      @confirm="sendToEmail"
    />

    <BookFormatDialogs
      ref="formatDialogs"
      :book="book"
      @changed="onInlineEpubWritten"
    />
    <BookAdminDialogs
      ref="adminDialogs"
      :book="book"
      :stamp-enabled="stamp_enabled"
      :stamp-default-position="stamp_default_position"
    />
    <BookAddPhysicalDialog />
  </div>
</template>

<script>
import MyNexusMarkdown from "~/components/MyNexusMarkdown.vue";
import MyNexusChatDialog from "~/components/MyNexusChatDialog.vue";
import AudioListDialog from "~/components/AudioListDialog.vue";
import SendToDeviceDialog from "~/components/SendToDeviceDialog.vue";
import SendToEmailDialog from "~/components/SendToEmailDialog.vue";
import BookSocialInfo from "~/components/BookSocialInfo.vue";
import BookReviewList from "~/components/BookReviewList.vue";
import BookReviewDialog from "~/components/BookReviewDialog.vue";
import BookReferDialog from "~/components/BookReferDialog.vue";
import BookRelatedLists from "~/components/BookRelatedLists.vue";
import BookFormatDialogs from "~/components/BookFormatDialogs.vue";
import BookAdminDialogs from "~/components/BookAdminDialogs.vue";
import BookAddPhysicalDialog from "~/components/BookAddPhysicalDialog.vue";
import BookDownloadDialog from "~/components/BookDownloadDialog.vue";
import BookListQuickAddMenu from "~/components/BookListQuickAddMenu.vue";
import WordCountIcon from "~/components/WordCountIcon.vue";
import BookAssociationsDialog from "~/components/BookAssociationsDialog.vue";
import EpubAnnotationMergeDialog from "~/components/EpubAnnotationMergeDialog.vue";
import EpubBottleDialog from "~/components/EpubBottleDialog.vue";
import { languageOptions } from "~/utils/languageCodes";
import { toStars } from "~/utils/rating";
import { mergeProps } from "vue";
import bookReadFormatsMixin from "~/mixins/bookReadFormats";
import bookReadingStateMixin from "~/mixins/bookReadingState";

import { useNuxtApp, useRoute, useHead } from "#app";
import usePageAsyncData from "~/composables/usePageAsyncData";

export default {
  async setup() {
    const route = useRoute();
    const nuxtApp = useNuxtApp();
    return usePageAsyncData(`book-detail:${route.params.bookid}`, () =>
      nuxtApp.$backend(`/book/${route.params.bookid}`),
    );
  },
  components: {
    MyNexusMarkdown,
    MyNexusChatDialog,
    AudioListDialog,
    SendToDeviceDialog,
    SendToEmailDialog,
    BookSocialInfo,
    BookReviewList,
    BookReviewDialog,
    BookReferDialog,
    BookRelatedLists,
    BookFormatDialogs,
    BookAdminDialogs,
    BookAddPhysicalDialog,
    BookDownloadDialog,
    BookListQuickAddMenu,
    WordCountIcon,
    BookAssociationsDialog,
    EpubAnnotationMergeDialog,
    EpubBottleDialog,
  },
  mixins: [bookReadFormatsMixin, bookReadingStateMixin],
  computed: {
    folderEnabled() {
      return !!this.$store.state.sys?.allow?.folder;
    },
    showUserInfo() {
      return this.$store.state.showUserInfo === true;
    },
    is_txt() {
      if (!this.book) return false;
      let formats = this.book.files.map((x) => x.format.toLowerCase());
      return formats.includes("txt");
    },
    pub_year: function () {
      if (this.book === null || this.book.pubdate == null) {
        return "N/A";
      }
      return this.book.pubdate.split("-")[0];
    },
    displayTags: function () {
      const tags = Array.isArray(this.book.tags) ? this.book.tags : [];
      return tags.filter((tag) => tag).slice(0, 6);
    },
    wordCountText: function () {
      if (!(this.book.word_count > 0)) return "";
      return `${this.$t("book.wordCount")}：${this.formatWordCount(
        this.book.word_count,
      )}`;
    },
    tiny: function () {
      return this.$vuetify.display.xs;
    },
    associationDefaultCategory() {
      const languages = String(this.book.languages || "").toLowerCase();
      return /(zho|chi|zh)/.test(languages) ? "original" : "translation";
    },
    isFavorite: function () {
      return this.book.state && this.book.state.favorite === 1;
    },
    isWants: function () {
      return this.book.state && this.book.state.wants === 1;
    },
    isAdmin: function () {
      return this.$store.state.user?.is_admin === true;
    },
    canInlineEpub: function () {
      if (!this.book) return false;
      const hasEpub = (this.book.files || []).some(
        (file) => String(file.format || "").toLowerCase() === "epub",
      );
      const revisionEnabled =
        this.$store.state.sys?.allow?.epub_revision === true;
      return this.isAdmin && hasEpub && revisionEnabled;
    },
    shareLinkEnabled: function () {
      return this.$store.state.sys?.allow?.share_link !== false;
    },
    mynexusStatus: function () {
      return this.book.mynexus_analysis?.status || "not_started";
    },
    mynexusIsActive: function () {
      return ["pending", "processing", "submitting"].includes(
        this.mynexusStatus,
      );
    },
    mynexusStatusLabel: function () {
      const keys = {
        pending: "book.mynexusAnalysisPending",
        processing: "book.mynexusAnalysisProcessing",
        submitting: "book.mynexusAnalysisPending",
        failed: "book.mynexusAnalysisFailed",
        completed: "book.mynexusAnalysisCompleted",
      };
      return this.$t(keys[this.mynexusStatus] || "book.mynexusAnalysisPending");
    },
    mynexusHasSupportedFormat: function () {
      return (this.book.files || []).some((file) =>
        ["epub", "txt"].includes(file.format.toLowerCase()),
      );
    },
    mynexusEnabled: function () {
      return this.aiModuleOn && this.$store.state.sys?.mynexus_enabled === true;
    },
    hasSecondaryManageActions: function () {
      return (
        this.aiModuleOn ||
        (this.isAdmin &&
          this.mynexusEnabled &&
          !this.book?.ai_companion_available) ||
        (this.isAdmin && this.shareLinkEnabled && this.book?.shared) ||
        this.folderEnabled
      );
    },
    canReview: function () {
      // 评价功能总开关（管理员在"浏览与阅读"里关闭时，整个评论区都不展示）
      return this.$store.state.sys?.allow?.book_review !== false;
    },
    allowReview: function () {
      return this.$store.state.user?.allow_review !== false;
    },
    canSubmitReview: function () {
      // 已被禁止发表评论：评论区仍展示（含自己的历史评论），但不能再新增/编辑，
      // 见 plan/Social_Reading_Plan.md §2.4b
      return this.canReview && this.allowReview;
    },
    hasReviews: function () {
      return this.myReview;
    },
    hasOwnReview: function () {
      return !!(this.myReview && this.myReview.id);
    },
    // 检查是否有兼容的文件格式
    hasCompatibleFormats: function () {
      if (!this.book || !this.book.files) return false;
      const supportedFormats = ["epub", "azw3", "pdf", "txt"];
      return this.book.files.some((file) =>
        supportedFormats.includes(file.format.toLowerCase()),
      );
    },

    // 是否存在可下载的文件
    hasDownloadableFiles: function () {
      if (!this.book || !this.book.files) return false;
      return this.book.files.length > 0;
    },

    // 获取要发送的文件格式（优先级：epub > azw3 > pdf）
    selectedFormat: function () {
      if (!this.book || !this.book.files) return "";
      const formatPriority = ["epub", "azw3", "pdf"];
      for (const format of formatPriority) {
        const file = this.book.files.find(
          (f) => f.format.toLowerCase() === format,
        );
        if (file) return format.toUpperCase();
      }
      return "";
    },

    hasEpubAzw3() {
      if (!this.book || !this.book.files) return false;
      return this.book.files.some((file) => {
        const format = file.format.toLowerCase();
        return format === "epub" || format === "azw3";
      });
    },

    hasEpubAzw3OrPDF() {
      if (!this.book || !this.book.files) return false;
      return this.book.files.some((file) => {
        const format = file.format.toLowerCase();
        return format === "epub" || format === "azw3" || format === "pdf";
      });
    },

    // 与后端 webserver/constants.py 的 META_WRITABLE_FORMATS 保持一致
    hasMetaWritableFormat() {
      if (!this.book || !this.book.files) return false;
      const writableFormats = ["epub", "azw3", "pdf", "djvu", "cbz", "fb2"];
      return this.book.files.some((file) =>
        writableFormats.includes(file.format.toLowerCase()),
      );
    },

    readNeedLogin() {
      return (
        this.$store.state.user?.is_login !== true &&
        !this.$store.state.sys.allow.read &&
        !this.guest_access
      );
    },

    readBlocked() {
      if (this.readNeedLogin) return true;
      return this.readFormats.length === 0;
    },

    readBlockedReason() {
      if (this.readNeedLogin) return this.$t("book.readNeedLogin");
      if (this.readFormats.length === 0) {
        return this.$t("book.readUnsupportedFormat");
      }
      return "";
    },

    hasEBooks() {
      if (!this.book || !this.book.files) {
        return false;
      }
      if (this.book.files.length === 0) {
        return false;
      }
      return true;
    },
    /** 有声书模块（sys.modules.audio）：关闭时转写/播放/音频列表一起消失 */
    audioModuleOn() {
      const mods =
        (this.$store.state.sys && this.$store.state.sys.modules) || {};
      return mods.audio !== false;
    },
    /** 共享阅读模块（sys.modules.shared_reading）：书单、书评、推荐、读书卡片 */
    sharedReadingModuleOn() {
      const mods =
        (this.$store.state.sys && this.$store.state.sys.modules) || {};
      return mods.shared_reading !== false;
    },
    /** 实体书模块（sys.modules.physical）：关闭后互转、册数与书架位置一起消失 */
    physicalModuleOn() {
      const mods =
        (this.$store.state.sys && this.$store.state.sys.modules) || {};
      return mods.physical !== false;
    },
    /** AI 模块（sys.modules.ai）：关闭后 AI 更新、MyNexus 解析与伴读一起消失 */
    aiModuleOn() {
      const mods =
        (this.$store.state.sys && this.$store.state.sys.modules) || {};
      return mods.ai !== false;
    },

    // 邮箱发送兼容的文件格式列表（EPUB/AZW3/PDF/MOBI/TXT），按优先级排序，供邮箱对话框中的格式选择使用
    compatibleEmailFormatFiles: function () {
      if (!this.book || !this.book.files) return [];
      const formatPriority = ["epub", "azw3", "pdf", "mobi", "txt"];
      return formatPriority
        .map((format) =>
          this.book.files.find((f) => f.format.toLowerCase() === format),
        )
        .filter(Boolean);
    },

    // 检查是否有兼容邮箱发送的文件格式（EPUB/AZW3/PDF/MOBI/TXT）
    hasCompatibleEmailFormats: function () {
      return this.compatibleEmailFormatFiles.length > 0;
    },

    voice_options() {
      return [
        {
          voice_name: "zh-CN-liaoning-XiaobeiNeural",
          display_name: this.$t("voice.xiaobei"),
          gender: "female",
          sample_file: "chinese/female/zh-CN-liaoning-XiaobeiNeural.mp3",
        },
        {
          voice_name: "zh-CN-XiaoxiaoNeural",
          display_name: this.$t("voice.xiaoxiao"),
          gender: "female",
          sample_file: "chinese/female/zh-CN-XiaoxiaoNeural.mp3",
        },
        {
          voice_name: "zh-CN-XiaoyiNeural",
          display_name: this.$t("voice.xiaoyi"),
          gender: "female",
          sample_file: "chinese/female/zh-CN-XiaoyiNeural.mp3",
        },
        {
          voice_name: "zh-HK-HiuGaaiNeural",
          display_name: this.$t("voice.xiaojia"),
          gender: "female",
          sample_file: "chinese/female/zh-HK-HiuGaaiNeural.mp3",
        },
        {
          voice_name: "zh-CN-YunjianNeural",
          display_name: this.$t("voice.yunjian"),
          gender: "male",
          sample_file: "chinese/male/zh-CN-YunjianNeural.mp3",
        },
        {
          voice_name: "zh-CN-YunxiNeural",
          display_name: this.$t("voice.yunxi"),
          gender: "male",
          sample_file: "chinese/male/zh-CN-YunxiNeural.mp3",
        },
        {
          voice_name: "zh-CN-YunyangNeural",
          display_name: this.$t("voice.yunyang"),
          gender: "male",
          sample_file: "chinese/male/zh-CN-YunyangNeural.mp3",
        },
        {
          voice_name: "zh-HK-WanLungNeural",
          display_name: this.$t("voice.yunlong"),
          gender: "male",
          sample_file: "chinese/male/zh-HK-WanLungNeural.mp3",
        },
        {
          voice_name: "en-US-AndrewNeural",
          display_name: this.$t("voice.andrew"),
          gender: "male",
          lang: "en-US",
          sample_file: "english/male/en-US-AndrewNeural.mp3",
        },
        {
          voice_name: "en-GB-RyanNeural",
          display_name: this.$t("voice.ray"),
          gender: "male",
          lang: "en-US",
          sample_file: "english/male/en-GB-RyanNeural.mp3",
        },
        {
          voice_name: "en-GB-SoniaNeural",
          display_name: this.$t("voice.sonia"),
          gender: "female",
          lang: "en-GB",
          sample_file: "english/female/en-GB-SoniaNeural.mp3",
        },
        {
          voice_name: "en-US-AnaNeural",
          display_name: this.$t("voice.ana"),
          gender: "female",
          lang: "en-US",
          sample_file: "english/female/en-US-AnaNeural.mp3",
        },
        {
          voice_name: "en-US-EmmaNeural",
          display_name: this.$t("voice.emma"),
          gender: "female",
          lang: "en-US",
          sample_file: "english/female/en-US-EmmaNeural.mp3",
        },
      ];
    },
  },
  data: () => ({
    // 新窗口打开时没有历史记录可后退，此时隐藏后退按钮（mounted 里赋值）
    canGoBack: true,
    err: "",
    msg: "",
    categories: [],
    categoryMenu: false,
    categorySelect: null,
    folderMenu: false,
    folderDraft: "",
    folderValid: true,
    folderSaving: false,
    manageActionsExpanded: false,
    book: {
      id: 0,
      title: "",
      files: [],
      tags: [],
      pubdate: "",
      state: { favorite: 0, wants: 0, read_state: 0 },
    },
    audios: { count: 0, files: [], status: "ok" },
    dialog_associations: false,
    // Audio status constants
    AUDIO_STATUS: {
      UNAVAILABLE: "unavailable",
      AVAILABLE: "available",
      PROCESSING: "processing",
      CONVERTED: "converted",
      FAILED: "failed",
      OK: "ok",
    },
    READING_STATE: {
      UNREAD: 0,
      READING: 1,
      FINISHED: 2,
    },
    BOOK_TYPE: {
      EBOOK: 0,
      PHYSICAL: 1,
    },
    debug: false,
    loaded: false,
    mynexusPollTimer: null,
    mynexusRequesting: false,
    mynexusChecking: false,
    mynexusChatOpen: false,
    dialog_mynexus_reanalyze: false,
    mynexusDescriptionTab: "description",
    ai_filling: false,
    catalog_extracting: false,
    word_count_extracting: false,
    catalogExpanded: false,
    editing_location: false,
    location_input: "",
    mail_to: "",
    kindle_sender: "",
    guest_access: null,
    reviewDialogOpen: false,
    myReview: null,
    // 转换中等待对话框
    dialog_converting: false,
    converting_poll_timer: null,
    converting_target_href: "",
    converting_format: "",
    autoReadStarted: false,
    dialog_epub2audio: false,
    dialog_audiolist: false,
    dialog_refer: false,
    dialog_msg: false,
    // 发送到设备对话框
    dialog_send_to_device: false,
    sending_to_device: false,
    read_pending: false,
    devices: [],

    dialog_book_share: false,
    // 发送到邮箱对话框
    dialog_send_to_email: false,
    sending_to_email: false,
    // 图章设置
    stamp_enabled: false,
    stamp_default_position: "bottom-right",
    epub2audio_processing: false,
    voice_name: "", // 语音名称，将从localStorage加载
    playing_sample: null,
    currentAudio: null,
    // Progress polling timer
    progressTimer: null,
    languageOptions,
    email_rules: function (email) {
      var re =
        /^(([^<>()[\]\\.,;:\s@"]+(\.[^<>()[\]\\.,;:\s@"]+)*)|(".+"))@((\[[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\])|(([a-zA-Z\-0-9]+\.)+[a-zA-Z]{2,}))$/;
      return (
        (email !== this.kindle_sender && re.test(email)) ||
        "Invalid email format"
      );
    },
  }),
  async created() {
    useHead(() => ({
      title: this.book.title,
    }));
    this.init(this.$route);
    this.mail_to = this.$store.state.user.kindle_email;

    if (process.client) {
      this.mail_to = this.$cookies.get("last_mailto");
      // 从localStorage获取上次使用的语音名称
      const lastUsedVoice = localStorage.getItem("last_used_voice_name");
      this.voice_name = lastUsedVoice || "zh-CN-XiaoxiaoNeural"; // 如果没有保存的语音，使用默认的晓晓
      this.manageActionsExpanded =
        localStorage.getItem("bookDetailManageActionsExpanded") === "1";
    } else {
      // 服务端渲染时使用默认语音
      this.voice_name = "zh-CN-XiaoxiaoNeural";
    }
  },
  async mounted() {
    this.canGoBack = window.history.length > 1;
    this.maybeAutoReadFromQuery();
    this.loadMyReview();
    // 先加载设备列表，等待完成后再加载设备偏好
    await this.getSettings();
    if (this.isAdmin) this.loadMyNexusAnalysis();
    else this.loadMyNexusAvailability();
  },
  watch: {
    // 监听audios数据变化，当数据加载完成后检查是否需要启动进度轮询
    audios: {
      handler(newValue, oldValue) {
        if (
          !newValue ||
          (oldValue && newValue && newValue.status === oldValue.status)
        )
          return;
        if (!process.client) return;
        if (this.loaded) return;
        this.loaded = true;
        if (newValue && newValue.status === this.AUDIO_STATUS.PROCESSING) {
          // 如果音频状态是正在处理中，启动进度轮询
          this.startAudioProgressPolling();
        }
      },
      immediate: true, // 立即执行一次，用于初始数据检查
      deep: true, // 深度监听对象变化
    },
    // 监听用户登录状态变化，当用户登录后重新加载设置
    "$store.state.user.is_login": {
      handler(newValue) {
        if (newValue === true) {
          this.getSettings();
        }
      },
    },
  },
  beforeRouteUpdate(to, from, next) {
    clearInterval(this.mynexusPollTimer);
    this.mynexusPollTimer = null;
    this.mynexusDescriptionTab = "description";
    this.$backend(`/book/${to.params.bookid}`)
      .then((response) => {
        Object.assign(this, response);
        this.init(to, next);
        this.$nextTick(() => {
          if (this.isAdmin) this.loadMyNexusAnalysis();
        });
      })
      .catch((error) => {
        console.error("Failed to load book details", error);
        this.$alert("error", this.$t("message.networkError"));
        next(error);
      });
  },
  beforeUnmount() {
    // 清理音频资源
    this.stopCurrentAudio();
    this.stopAudioProgressPolling();
    this.stopConvertingPolling();
    clearInterval(this.mynexusPollTimer);
  },
  methods: {
    mergeActivatorProps(props, tooltipProps) {
      return mergeProps(props, tooltipProps);
    },
    toStars,
    async loadMyNexusAnalysis() {
      if (
        !this.isAdmin ||
        !this.mynexusEnabled ||
        !this.book?.id ||
        !this.book?.mynexus_configured
      )
        return;
      const bookId = this.book.id;
      try {
        const response = await this.$backend(
          `/book/${bookId}/mynexus/analysis`,
        );
        if (!this.book || this.book.id !== bookId) return;
        if (response.err !== "ok") {
          this.book.mynexus_error =
            response.msg || this.$t("book.mynexusAnalysisFailed");
          return;
        }
        this.book.mynexus_error = "";
        this.book.mynexus_analysis = response.analysis;
        if (response.analysis.status === "completed") {
          this.book.ai_companion_available = true;
          this.book.ai_reading_guide = response.analysis.reading_guide || "";
        }
        if (
          ["pending", "processing", "submitting"].includes(
            response.analysis.status,
          )
        ) {
          if (!this.mynexusPollTimer) {
            this.mynexusPollTimer = setInterval(this.loadMyNexusAnalysis, 5000);
          }
        } else {
          clearInterval(this.mynexusPollTimer);
          this.mynexusPollTimer = null;
        }
      } catch (error) {
        if (this.book && this.book.id === bookId) {
          this.book.mynexus_error =
            error.message || this.$t("book.mynexusChatFailed");
        }
      }
    },
    async loadMyNexusAvailability() {
      if (
        this.isAdmin ||
        !this.mynexusEnabled ||
        this.$store.state.user?.is_login !== true ||
        !this.book?.id ||
        this.book.ai_companion_available
      )
        return;
      const bookId = this.book.id;
      try {
        const response = await this.$backend(
          `/book/${bookId}/mynexus/availability`,
        );
        if (!this.book || this.book.id !== bookId) return;
        if (response.err === "ok" && response.available) {
          this.book.ai_companion_available = true;
          this.book.ai_reading_guide = response.reading_guide || "";
        }
      } catch (error) {
        console.error("Failed to refresh MyNexus availability:", error);
      }
    },
    async openMyNexusChat() {
      if (!this.book?.id || !this.mynexusEnabled || this.mynexusChecking)
        return;
      const bookId = this.book.id;
      this.mynexusChecking = true;
      try {
        // Ask MyNexus whether the book still exists and is ready before
        // opening the companion session.
        const response = await this.$backend(
          `/book/${bookId}/mynexus/availability?verify=1`,
        );
        if (!this.book || this.book.id !== bookId) return;
        if (response.err !== "ok") {
          this.$alert(
            "error",
            response.msg || this.$t("book.mynexusChatFailed"),
          );
          return;
        }
        if (response.available) {
          this.mynexusChatOpen = true;
          return;
        }
        this.onMyNexusUnavailable(response.reason || "missing");
      } catch (error) {
        this.$alert(
          "error",
          error.message || this.$t("book.mynexusChatFailed"),
        );
      } finally {
        this.mynexusChecking = false;
      }
    },
    onMyNexusUnavailable() {
      if (!this.book) return;
      this.book.ai_companion_available = false;
      this.book.ai_reading_guide = "";
      this.dialog_mynexus_reanalyze = true;
    },
    confirmMyNexusReanalyze() {
      this.dialog_mynexus_reanalyze = false;
      if (!this.isAdmin) {
        this.$alert("warning", this.$t("book.mynexusReanalyzeAdminOnly"));
        return;
      }
      this.startMyNexusAnalysis();
    },
    async startMyNexusAnalysis() {
      if (!this.mynexusEnabled || !this.book?.id) return;
      if (!this.book.mynexus_configured) {
        this.$alert("warning", this.$t("book.mynexusNotConfigured"));
        return;
      }
      const bookId = this.book.id;
      this.mynexusRequesting = true;
      try {
        const response = await this.$backend(
          `/book/${bookId}/mynexus/analysis`,
          { method: "POST" },
        );
        if (!this.book || this.book.id !== bookId) return;
        if (response.err !== "ok") {
          this.$alert(
            "error",
            response.msg || this.$t("book.mynexusAnalysisFailed"),
          );
          this.loadMyNexusAnalysis();
        } else {
          this.book.mynexus_analysis = response.analysis;
          if (
            ["pending", "processing", "submitting"].includes(
              response.analysis.status,
            )
          ) {
            if (!this.mynexusPollTimer) {
              this.mynexusPollTimer = setInterval(
                this.loadMyNexusAnalysis,
                5000,
              );
            }
          } else if (response.analysis.status === "completed") {
            this.book.ai_companion_available = true;
            this.book.ai_reading_guide = response.analysis.reading_guide || "";
          }
        }
      } catch (error) {
        this.$alert(
          "error",
          error.message || this.$t("book.mynexusAnalysisFailed"),
        );
      } finally {
        this.mynexusRequesting = false;
      }
    },
    authorAvatarUrl(author) {
      const ts = Math.floor(Date.now() / 10000) * 10000;
      return `/get/author/avatar/${author}?t=${ts}`;
    },
    // 分格式阅读时长/进度统计的展示格式化
    formatReadingDuration(totalSeconds) {
      const seconds = totalSeconds || 0;
      const hours = Math.floor(seconds / 3600);
      const minutes = Math.floor((seconds % 3600) / 60);
      if (hours <= 0) {
        return this.$t("book.readingStats.durationMinutes", { minutes });
      }
      return this.$t("book.readingStats.durationHoursMinutes", {
        hours,
        minutes,
      });
    },
    formatReadingProgress(stat) {
      if (stat.state === 1) return "100%";
      if (stat.progress_percent === null || stat.progress_percent === undefined)
        return "-";
      return `${stat.progress_percent}%`;
    },
    formatReadingDate(isoString) {
      if (!isoString) return "";
      return new Date(isoString).toLocaleDateString();
    },
    downloadBook() {
      this.$refs.downloadDialog?.download();
    },
    async loadMyReview() {
      if (!this.canReview || this.$store.state.user?.is_login !== true) return;
      try {
        const rsp = await this.$backend(`/book/${this.book.id}/review`);
        if (rsp.err === "ok") {
          this.myReview = rsp.review || null;
        }
      } catch (e) {
        // 静默失败，只影响 like 图标的高亮状态，不影响其它功能
      }
    },
    openReviewDialog() {
      if (!this.canSubmitReview) return;
      this.reviewDialogOpen = true;
    },
    onReviewSaved(review) {
      this.myReview = review || this.myReview;
      this.$nextTick(() => {
        this.$refs.socialInfo?.refresh();
        this.$refs.reviewList?.refresh();
      });
    },
    init(route, next) {
      this.$store.commit("navbar", true);
      var rsp = this;
      if (rsp.err !== "ok") {
        this.$alert("error", rsp.msg, "/");
      }
      if (next) next();
    },
    onShareChanged(shared) {
      this.book.shared = shared;
    },
    switchToAudioPlayer() {
      if (
        this.audios.status === this.AUDIO_STATUS.CONVERTED &&
        this.audios.count > 0
      ) {
        // 切换到音频播放页面, /audio/<bid>
        this.$router.push("/audio/" + this.book.id);
      } else {
        this.switchAudioDialog();
      }
    },
    switchAudioDialog() {
      // 如果没有电子书，则不允许转换音频
      if (!this.hasEBooks) {
        return;
      }

      if (
        this.audios.status === this.AUDIO_STATUS.UNAVAILABLE ||
        this.audios.status === this.AUDIO_STATUS.FAILED
      ) {
        this.dialog_epub2audio = !this.dialog_epub2audio;
      } else {
        this.dialog_audiolist = !this.dialog_audiolist;
        // Start progress polling when opening audio list dialog
        if (
          this.dialog_audiolist &&
          this.audios.status === this.AUDIO_STATUS.PROCESSING
        ) {
          this.startAudioProgressPolling();
        } else {
          this.stopAudioProgressPolling();
        }
      }
    },
    sendToKindle() {
      if (process.client) {
        this.$cookies.set("last_mailto", this.mail_to);
      }
      this.$backend("/book/" + this.book.id + "/push", {
        method: "POST",
        body: "mail_to=" + this.mail_to,
        headers: {
          "Content-Type": "application/x-www-form-urlencoded",
        },
      }).then((rsp) => {
        this.dialog_epub2audio = false;
        if (rsp.err === "ok") {
          this.$alert("success", rsp.msg, "#");
        } else {
          this.$alert("error", rsp.msg, "#");
        }
      });
    },
    generateAudio() {
      // 保存选择的语音名称到localStorage
      if (process.client) {
        localStorage.setItem("last_used_voice_name", this.voice_name);
      }

      // Get the voice in voiceOptions according to the voice name
      const selectedVoice = this.voice_options.find(
        (v) => v.voice_name === this.voice_name,
      );
      const voiceLang = (selectedVoice && selectedVoice.lang) || "zh-CN";

      this.$backend(`/audio/${this.book.id}/conversion`, {
        method: "POST",
        body: JSON.stringify({ voice: this.voice_name, language: voiceLang }),
      }).then((rsp) => {
        if (rsp.err === "ok") {
          this.epub2audio_processing = true;
          this.dialog_epub2audio = false;
          this.dialog_audiolist = false;
          this.startAudioProgressPolling();
          this.$alert("success", this.$t("book.audioGenerated"));
        } else {
          this.stopAudioProgressPolling();
          this.$alert("error", rsp.msg);
        }
      });
    },
    generateCover() {
      this.$backend("/book/" + this.book.id + "/cover", {
        method: "POST",
      }).then((rsp) => {
        if (rsp.err === "ok") {
          location.reload();
        } else {
          this.$alert("error", rsp.msg);
        }
      });
    },
    cropCover() {
      this.$backend("/book/crop_cover", {
        method: "POST",
        body: JSON.stringify({ id: this.book.id }),
      }).then((rsp) => {
        if (rsp.err === "ok") {
          var updated = rsp.data.updated || 0;
          if (updated > 0) {
            location.reload();
          } else {
            this.$alert("success", this.$t("book.noNeedCrop"));
          }
        } else {
          this.$alert("error", rsp.msg);
        }
      });
    },
    openReadingTimeBackfill() {
      this.$refs.reading_time_backfill.open(this.book.id);
    },
    openAnnotationMerge() {
      this.$refs.epub_annotation_merge.open(this.book.id);
    },
    openBottles() {
      this.$refs.epub_bottles.open(this.book.id);
    },
    async onInlineEpubWritten() {
      try {
        const rsp = await this.$backend(`/book/${this.book.id}`);
        if (rsp && rsp.id) {
          this.book = rsp;
        }
      } catch (error) {
        console.error("Failed to refresh book detail:", error);
      }
    },
    onReadingTimeSaved() {
      location.reload();
    },
    updateTags() {
      this.$backend("/book/" + this.book.id + "/tags", {
        method: "POST",
      }).then((rsp) => {
        if (rsp.err === "ok") {
          this.$alert("success", this.$t("book.updateTagsSuccessful"));
          location.reload();
        } else {
          this.$alert("error", rsp.msg);
        }
      });
    },
    aiFillBook() {
      if (this.ai_filling) return;
      this.ai_filling = true;
      this.$backend("/book/" + this.book.id + "/aifill", {
        method: "POST",
      })
        .then((rsp) => {
          if (rsp.err === "ok") {
            this.$alert("success", this.$t("book.aiUpdateSuccess"));
            location.reload();
          } else {
            this.$alert("error", rsp.msg);
          }
        })
        .finally(() => {
          this.ai_filling = false;
        });
    },
    extractCatalog() {
      if (this.catalog_extracting) return;
      this.catalog_extracting = true;
      this.$backend("/book/" + this.book.id + "/catalog", {
        method: "POST",
      })
        .then((rsp) => {
          if (rsp.err === "ok") {
            this.book.catalog = rsp.catalog || "";
            this.catalogExpanded = true;
            this.$alert(
              "success",
              rsp.msg || this.$t("book.extractCatalogSuccess"),
            );
          } else {
            this.$alert(
              "error",
              rsp.msg || this.$t("book.extractCatalogFailed"),
            );
          }
        })
        .catch(() => {
          this.$alert("error", this.$t("book.extractCatalogFailed"));
        })
        .finally(() => {
          this.catalog_extracting = false;
        });
    },
    extractWordCount() {
      if (this.word_count_extracting) return;
      this.word_count_extracting = true;
      this.$backend("/book/" + this.book.id + "/word_count", {
        method: "POST",
      })
        .then((rsp) => {
          if (rsp.err === "ok") {
            this.book.word_count = rsp.word_count || 0;
            this.$alert(
              "success",
              rsp.msg || this.$t("book.extractWordCountSuccess"),
            );
          } else {
            this.$alert(
              "error",
              rsp.msg || this.$t("book.extractWordCountFailed"),
            );
          }
        })
        .catch(() => {
          this.$alert("error", this.$t("book.extractWordCountFailed"));
        })
        .finally(() => {
          this.word_count_extracting = false;
        });
    },
    formatWordCount(count) {
      const value = Number(count) || 0;
      try {
        return new Intl.NumberFormat(this.$i18n.locale, {
          notation: "compact",
          maximumFractionDigits: 1,
        }).format(value);
      } catch (e) {
        return value.toLocaleString();
      }
    },
    setSole() {
      // 设置为私藏
      this.$backend("/book/" + this.book.id + "/setsole", {
        method: "POST",
      }).then((rsp) => {
        if (rsp.err === "ok") {
          this.$alert("success", this.$t("message.success"));
          this.$router.push("/book/" + this.book.id);
          location.reload();
        } else {
          this.$alert("error", rsp.msg);
        }
      });
    },
    exchangeBookType() {
      this.$backend("/book/exchange_type", {
        method: "POST",
        body: JSON.stringify({ idlist: [this.book.id] }),
      }).then((rsp) => {
        if (rsp.err !== "ok") {
          this.$alert("error", rsp.msg);
          return;
        }
        const result = rsp.results && rsp.results[0];
        if (result && result.status === "success") {
          this.$alert("success", result.msg);
          location.reload();
        } else {
          this.$alert("error", (result && result.msg) || rsp.msg);
        }
      });
    },
    saveMetaToFile() {
      // 保存元数据到书籍文件
      if (!this.hasMetaWritableFormat) {
        this.$alert("error", this.$t("book.needEpubOrAzw3"));
        return;
      }

      this.$backend("/book/" + this.book.id + "/savemeta", {
        method: "POST",
      })
        .then((rsp) => {
          if (rsp.err === "ok") {
            this.$alert("success", rsp.msg || this.$t("book.saveMetaSuccess"));
          } else {
            this.$alert("error", rsp.msg || this.$t("book.saveMetaFailed"));
          }
        })
        .catch((_err) => {
          this.$alert("error", this.$t("book.saveMetaFailed"));
        });
    },
    playSampleVoice(voiceOption) {
      if (this.playing_sample === voiceOption.voice_name) {
        // 如果正在播放相同的样本，则停止播放
        this.stopCurrentAudio();
        return;
      }

      // 停止当前播放的音频
      this.stopCurrentAudio();

      // 设置正在播放状态
      this.playing_sample = voiceOption.voice_name;

      // 创建音频对象并播放
      const audioUrl = `/static/epub_to_audio/samples/${voiceOption.sample_file}`;
      this.currentAudio = new Audio(audioUrl);

      this.currentAudio.addEventListener("ended", () => {
        this.playing_sample = null;
        this.currentAudio = null;
      });

      this.currentAudio.addEventListener("error", () => {
        this.playing_sample = null;
        this.currentAudio = null;
        this.$alert("error", this.$t("message.audioLoadFailed"));
      });

      this.currentAudio.play().catch(() => {
        this.playing_sample = null;
        this.currentAudio = null;
        this.$alert("error", this.$t("message.audioPlayFailed"));
      });
    },
    stopCurrentAudio() {
      if (this.currentAudio) {
        this.currentAudio.pause();
        this.currentAudio = null;
      }
      this.playing_sample = null;
    },
    startAudioProgressPolling() {
      this.stopAudioProgressPolling(); // Clear any existing timer
      // 模块关闭时后端已不再返回 audios，这里再兜一层：不轮询，省请求
      if (!this.audioModuleOn) {
        return;
      }
      this.progressTimer = setInterval(() => {
        this.updateAudioProgress();
      }, 10000); // Poll every 10 seconds
    },
    stopAudioProgressPolling() {
      if (this.progressTimer) {
        clearInterval(this.progressTimer);
        this.progressTimer = null;
      }
    },
    // 启动目标格式的解析/转换任务（如已就绪则后端直接返回就绪状态）
    async startReadConversion(formatKey) {
      try {
        if (formatKey === "txt") {
          return await this.$backend(
            `/book/txt/parser?id=${this.book.id}&test=0`,
          );
        }
        return await this.$backend(`/book/${this.book.id}/read`, {
          method: "POST",
          body: JSON.stringify({ format: formatKey }),
        });
      } catch (e) {
        return null;
      }
    },
    // 轮询目标格式的解析/转换状态
    async pollReadConversion(formatKey) {
      try {
        if (formatKey === "txt") {
          return await this.$backend(
            `/book/txt/parser?id=${this.book.id}&test=1`,
          );
        }
        return await this.$backend(`/book/${this.book.id}/read`, {
          method: "POST",
          body: JSON.stringify({ format: formatKey }),
        });
      } catch (e) {
        return null;
      }
    },
    // 判断目标格式是否已就绪
    isReadConversionReady(formatKey, rsp) {
      if (!rsp || rsp.err !== "ok") return false;
      if (formatKey === "txt") return rsp.msg === "parsed";
      return !!(rsp.data && rsp.data.status === "ready");
    },
    // 阅读按钮点击：epub/txt格式需要先检查解析/转换状态，其它格式直接打开
    async onReadClick(event, fmt) {
      event.preventDefault();
      if (!fmt || this.readBlocked || this.read_pending) return;
      const popup = window.open("", "_blank");
      this.read_pending = true;
      try {
        if (fmt.key === "txt") {
          // txt 只做只读状态查询（test=1），解析交给阅读器自己，避免首屏请求与目录扫描并发
          const txtRsp = await this.pollReadConversion(fmt.key);
          if (txtRsp && txtRsp.err === "user.need_login") {
            if (popup) popup.close();
            this.$router.push("/login");
            return;
          }
          if (!txtRsp || txtRsp.err !== "ok") {
            if (popup) popup.close();
            console.warn("[book-detail] read check failed:", txtRsp && txtRsp.err);
            this.$alert("error", (txtRsp && txtRsp.msg) || "");
            return;
          }
          this.openReadTarget(fmt.href, popup);
          return;
        }
        await this.startReadWithConversion(fmt, false, popup);
      } finally {
        this.read_pending = false;
      }
    },
    openReadTarget(href, popup) {
      if (popup && !popup.closed) {
        popup.opener = null;
        popup.location.href = href;
        return;
      }
      window.location.href = href;
    },
    async startReadWithConversion(fmt, sameTab = false, popup = null) {
      const rsp = await this.startReadConversion(fmt.key);
      if (!rsp) {
        if (popup) popup.close();
        console.warn("[book-detail] read conversion request failed:", fmt.key);
        this.$alert("error", this.$t("book.defaultFailedReason"));
        return;
      }
      if (rsp.err === "user.need_login") {
        if (popup) popup.close();
        this.$router.push("/login");
        return;
      }
      if (rsp.err !== "ok") {
        if (popup) popup.close();
        console.warn("[book-detail] read conversion error:", rsp.err);
        this.$alert("error", rsp.msg);
        return;
      }

      if (this.isReadConversionReady(fmt.key, rsp)) {
        if (sameTab) window.location.href = fmt.href;
        else this.openReadTarget(fmt.href, popup);
        return;
      }

      if (popup) popup.close();
      this.converting_target_href = fmt.href;
      this.converting_format = fmt.key;
      this.dialog_converting = true;
      this.startConvertingPolling();
    },
    async maybeAutoReadFromQuery() {
      const key =
        this.$route && this.$route.query ? this.$route.query.read : "";
      if (!process.client || !key || this.autoReadStarted) return;
      const fmt = this.readFormats.find((f) => f.key === key);
      if (!fmt) return;
      this.autoReadStarted = true;
      await this.startReadWithConversion(fmt, true);
    },
    startConvertingPolling() {
      this.stopConvertingPolling();
      this.converting_poll_timer = setInterval(() => {
        this.pollConvertingStatus();
      }, 3000);
    },
    stopConvertingPolling() {
      if (this.converting_poll_timer) {
        clearInterval(this.converting_poll_timer);
        this.converting_poll_timer = null;
      }
    },
    async pollConvertingStatus() {
      const rsp = await this.pollReadConversion(this.converting_format);
      if (this.isReadConversionReady(this.converting_format, rsp)) {
        const href = this.converting_target_href;
        this.cancelConvertingDialog();
        window.location.href = href;
      }
    },
    // 取消转换轮询等待
    cancelConvertingDialog() {
      this.stopConvertingPolling();
      this.dialog_converting = false;
      this.converting_target_href = "";
      this.converting_format = "";
    },
    async updateAudioProgress() {
      try {
        const response = await this.$backend(`/book/${this.book.id}`);
        if (response.audios) {
          this.audios = response.audios;

          // Stop polling if conversion is complete or failed
          if (this.audios.status !== this.AUDIO_STATUS.PROCESSING) {
            this.stopAudioProgressPolling();
          }
        }
      } catch (error) {
        console.error("Failed to update audio progress:", error);
        // Continue polling even if one request fails
      }
    },
    async clearConversion() {
      this.stopCurrentAudio();
      try {
        let endpoint;
        let successMessage;
        let isDelete = false;

        if (this.audios.status === this.AUDIO_STATUS.PROCESSING) {
          // Cancel the conversion
          endpoint = `/audio/${this.book.id}/cancel`;
          successMessage = this.$t("book.conversionCancelled");
        } else if (this.audios.status === this.AUDIO_STATUS.CONVERTED) {
          // Delete the audio files
          endpoint = `/audio/${this.book.id}/delete`;
          successMessage = this.$t("book.audioFilesDeleted");
          isDelete = true;
        } else {
          return; // No action needed for other statuses
        }

        const response = await this.$backend(endpoint, {
          method: "POST",
        });

        if (response.err === "ok") {
          this.$alert("success", successMessage);
          // Stop any ongoing polling
          this.stopAudioProgressPolling();
          // Close the dialog
          this.dialog_audiolist = false;
          if (isDelete) {
            // Reset audio status
            this.audios = { count: 0, files: [], status: "unavailable" };
          } else {
            this.audios.status = this.AUDIO_STATUS.CONVERTED;
          }
        } else {
          this.$alert(
            "error",
            response.msg || this.$t("message.operationFailed"),
          );
        }
      } catch (error) {
        console.error("Failed to clear conversion:", error);
        this.$alert("error", this.$t("message.operationFailed"));
      }
    },
    onAssociationsChanged() {
      this.$refs.relatedLists?.loadAssociationBooks();
    },

    // 加载设置（设备列表和分类列表）
    async getSettings() {
      if (this.$store.state.user?.is_login !== true) {
        this.devices = [];
        this.categories = [];
        return;
      }
      try {
        const [settingsResponse, devicesResponse] = await Promise.all([
          this.$backend("/admin/settings").catch(() => null),
          this.$backend("/user/devices").catch(() => null),
        ]);
        const personalDevices =
          (devicesResponse?.err === "ok" ? devicesResponse.devices : null) ||
          [];
        const globalDevices =
          (settingsResponse?.err === "ok"
            ? settingsResponse.settings?.DEVICES
            : null) || [];
        // Merge: personal devices first, then global devices not already present by name
        const usedNames = new Set(personalDevices.map((d) => d.name));
        const extraGlobal = globalDevices.filter((d) => !usedNames.has(d.name));
        this.devices = [...personalDevices, ...extraGlobal];
        // 获取图章默认位置
        if (settingsResponse?.err === "ok") {
          this.stamp_default_position =
            settingsResponse.settings.STAMP_POSITION || "bottom-right";
          this.stamp_enabled = settingsResponse.settings?.ENABLE_STAMP_FEATURE;
        }
        // 分类列表异步加载，不阻塞设置请求与 UI
        this.loadCategories(settingsResponse?.settings?.BOOK_NAV || "");
      } catch (error) {
        console.error("Failed to get settings:", error);
      }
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
          const dbCategories = (response.categories || [])
            .map((c) => c.name)
            .filter((c) => c && !seen.has(c));
          this.categories = [...navCategories, ...dbCategories];
          // 添加国际化的"清除"选项
          this.categories.push(this.$t("book.clearCategory"));
        }
      } catch (error) {
        console.error("Failed to load categories:", error);
      }
    },

    onCategorySelected(category) {
      this.categoryMenu = false;
      this.categorySelect = null;
      if (category) {
        this.setCategory(category);
      }
    },

    async setCategory(category) {
      try {
        // 如果category是国际化的"清除"选项，则传空值到接口
        let categoryToSend = category;
        if (categoryToSend === this.$t("book.clearCategory")) {
          categoryToSend = "";
        }

        const response = await this.$backend(`/book/${this.book.id}/category`, {
          method: "POST",
          body: JSON.stringify({ category: categoryToSend }),
        });
        if (response.err === "ok") {
          this.book.category = categoryToSend;
          this.$alert("success", "分类更新成功");
        } else {
          this.$alert("error", response.msg || "更新失败");
        }
      } catch (error) {
        console.error("更新分类失败:", error);
        this.$alert("error", this.$t("message.networkError"));
      }
    },

    onFolderMenuToggle(opened) {
      if (opened) {
        this.folderDraft = this.book.folder || "";
      }
    },

    async saveFolder() {
      this.folderSaving = true;
      try {
        const response = await this.$backend(`/book/${this.book.id}/folder`, {
          method: "POST",
          body: JSON.stringify({ folder: this.folderDraft }),
        });
        if (response.err === "ok") {
          this.book.folder = this.folderDraft;
          this.folderMenu = false;
          this.$alert("success", this.$t("folder.updated"));
        } else {
          this.$alert("error", response.msg || this.$t("folder.invalid"));
        }
      } catch (error) {
        console.error("更新目录失败:", error);
        this.$alert("error", this.$t("message.networkError"));
      } finally {
        this.folderSaving = false;
      }
    },

    startEditLocation() {
      this.location_input = this.book.location || "";
      this.editing_location = true;
    },

    cancelEditLocation() {
      this.editing_location = false;
    },

    async confirmEditLocation() {
      const location = this.location_input.trim();
      try {
        const response = await this.$backend(`/book/${this.book.id}/location`, {
          method: "POST",
          body: JSON.stringify({ location }),
        });
        if (response.err === "ok") {
          this.book.location = location;
          this.editing_location = false;
        } else {
          this.$alert("error", response.msg || "更新失败");
        }
      } catch (error) {
        console.error("更新位置失败:", error);
        this.$alert("error", this.$t("message.networkError"));
      }
    },

    toggleManageActions() {
      this.manageActionsExpanded = !this.manageActionsExpanded;
      if (process.client) {
        localStorage.setItem(
          "bookDetailManageActionsExpanded",
          this.manageActionsExpanded ? "1" : "0",
        );
      }
    },

    languageName(code) {
      const found = this.languageOptions.find((opt) => opt.code === code);
      return found ? found.name : code;
    },

    // 发送到设备
    async sendToDevice({ deviceInfo, deviceName }) {
      this.sending_to_device = true;
      try {
        let requestBody;
        if (deviceInfo.type === "kindle") {
          requestBody = {
            device_type: "kindle",
            mailbox: deviceInfo.mailbox,
          };
        } else if (deviceInfo.type === "ftp") {
          const url = `${deviceInfo.ip}:${deviceInfo.port}`;
          requestBody = {
            device_type: "ftp",
            device_url: url,
            ftp_username: deviceInfo.ftp_username || "",
            ftp_password: deviceInfo.ftp_password || "",
            ftp_path: deviceInfo.ftp_path || "",
          };
        } else {
          const url = `${deviceInfo.schema || "http"}://${deviceInfo.ip}:${deviceInfo.port}`;
          requestBody = {
            device_type: deviceInfo.type,
            device_url: url,
          };
        }

        const response = await this.$backend(
          `/book/${this.book.id}/send_to_device`,
          {
            method: "POST",
            body: JSON.stringify(requestBody),
          },
        );

        if (response.err === "ok") {
          this.$alert(
            "success",
            this.$t("message.sendDeviceSuccess", { name: deviceName }),
          );
          this.dialog_send_to_device = false;
        } else {
          this.$alert(
            "error",
            response.msg || this.$t("message.sendDeviceFailed"),
          );
        }
      } catch (error) {
        this.$alert("error", this.$t("message.sendDeviceFailed"));
      } finally {
        this.sending_to_device = false;
      }
    },

    // 邮箱地址验证
    isValidEmail(email) {
      const emailPattern = /^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$/;
      return emailPattern.test(email);
    },

    // 打开邮箱对话框
    openEmailDialog() {
      this.dialog_send_to_email = true;
    },

    // 发送到邮箱
    async sendToEmail({ email, format }) {
      this.sending_to_email = true;
      try {
        const response = await this.$backend(`/book/${this.book.id}/mailto`, {
          method: "POST",
          body: JSON.stringify({ email, format }),
        });

        if (response.err === "ok") {
          if (this.$store.state.user) {
            this.$store.state.user.last_share_email = email;
          }
          this.$alert("success", this.$t("book.sendToEmailSuccess", { email }));
          this.dialog_send_to_email = false;
        } else {
          if (response.err === "file.too_large") {
            this.$refs.sendToEmailDialog?.setWarning(response.msg);
          } else {
            this.$alert(
              "error",
              response.msg || this.$t("book.sendToEmailFailed"),
            );
          }
        }
      } catch (error) {
        console.error("发送邮件失败:", error);
        this.$alert("error", this.$t("book.sendToEmailFailed"));
      } finally {
        this.sending_to_email = false;
      }
    },
  },
};
</script>

<style>
.v-application .book-title.text-h4 {
  text-align: left;
  margin-top: 0;
}

/* 分类下拉外层菜单的 .v-overlay__content 会渲染出一个无法使用的滚动条；
   通过 content-class 只给这个外层菜单加类名，避免影响 v-autocomplete 自身
   建议列表所用的（无类名）.v-overlay__content，否则会连带隐藏建议列表的滚动条。 */
.mt-category-menu {
  overflow-y: hidden !important;
}

.finished-mark {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  z-index: 2;
  width: 40%;
  opacity: 0.8;
  pointer-events: none;
  line-height: 0;
}
.finished-mark img {
  width: 100%;
  height: auto;
}
.reading-stats-block {
  margin-top: 8px;
  width: 100%;
}
.reading-stats-row {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  align-items: center;
  gap: 4px 10px;
  font-size: 0.75rem;
  line-height: 1.4;
  color: var(--at-text-secondary);
  padding: 2px 0;
}
.reading-stats-item {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  white-space: nowrap;
}

.book-action-btns {
  display: flex;
  gap: 8px;
}
.book-toolbar-left .v-btn,
.title-actions .v-btn {
  background-color: var(--at-neu-bg) !important;
  box-shadow: var(--at-neu-shadow-raised-sm) !important;
  transition:
    box-shadow 180ms ease,
    transform 180ms ease,
    background-color 180ms ease;
}
.title-actions .v-btn {
  width: 36px !important;
  height: 36px !important;
  min-width: 36px !important;
}
.book-toolbar-left .v-btn:not(.v-btn--disabled):hover,
.title-actions .v-btn:not(.v-btn--disabled):hover {
  box-shadow: var(--at-neu-shadow-raised) !important;
}
.book-toolbar-left .v-btn:not(.v-btn--disabled):active,
.book-toolbar-left .v-btn:not(.v-btn--disabled).v-btn--active,
.title-actions .v-btn:not(.v-btn--disabled):active,
.title-actions .v-btn:not(.v-btn--disabled).v-btn--active {
  box-shadow: var(--at-neu-shadow-inset-sm) !important;
  transform: translateY(1px);
}
.book-toolbar-left .v-btn.v-btn--disabled,
.title-actions .v-btn.v-btn--disabled {
  box-shadow: var(--at-neu-shadow-inset-sm) !important;
}
html[data-appearance-dark="1"] .book-toolbar-card.v-card.neu-card,
.v-theme--dark .book-toolbar-card.v-card.neu-card {
  background-color: var(--at-bg-subtle-soft) !important;
}
.book-detail-toolbar {
  background-color: transparent;
}
.book-toolbar-row {
  --v-col-gap-x: 0px;
  --v-col-gap-y: 0px;
  flex-wrap: nowrap;
}
.book-toolbar-left,
.book-toolbar-right {
  flex-wrap: nowrap;
}
.book-toolbar-left {
  gap: 8px;
}
@media (max-width: 1279.98px) {
  .book-toolbar-left > .v-btn:first-child {
    margin-inline-start: 0;
  }
}
@media (min-width: 1280px) {
  .book-toolbar-row {
    --v-col-gap-x: 24px;
    margin-inline: -16px;
  }
  .book-toolbar-left {
    flex: 0 0 calc(33.3333% - 16px);
    padding-inline-start: 4px;
  }
  .book-toolbar-right {
    flex: 0 0 calc(66.6667% - 8px);
    padding-inline: 8px 16px;
  }
}
@media (max-width: 600px) {
  .book-action-btns {
    gap: 0;
  }
  .book-action-btns .v-btn {
    width: 30px !important;
    height: 30px !important;
    min-width: 30px !important;
    min-height: 30px !important;
  }
}

/* Scrollbar for audio list, matching the app-navigation-drawer scrollbar in AppHeader.vue */
.audio-scroll-container {
  scrollbar-width: thin;
  scrollbar-color: color-mix(in srgb, var(--at-color-primary) 55%, transparent)
    var(--at-bg-subtle);
}

.audio-scroll-container::-webkit-scrollbar {
  width: 8px;
}

.audio-scroll-container::-webkit-scrollbar-track {
  background: transparent;
  border-radius: 6px;
}

.audio-scroll-container::-webkit-scrollbar-thumb {
  background: color-mix(in srgb, var(--at-color-primary) 55%, transparent);
  border-radius: var(--at-radius-sm);
  transition: all 0.3s ease;
}

.audio-scroll-container::-webkit-scrollbar-thumb:hover {
  background: color-mix(in srgb, var(--at-color-primary) 75%, transparent);
  box-shadow: 0 0 10px
    color-mix(in srgb, var(--at-color-primary) 42%, transparent);
}

.audio-scroll-container::-webkit-scrollbar-corner {
  background: transparent;
}

.align-right {
  text-align: right;
}

.book-footer {
  padding-top: 0;
  padding-bottom: 3px;
}

.tag-chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.chip-my-2px {
  margin: 1px 2px 3px 2px !important;
}

/* 本页 chip 统一扁平材质：无拟物投影，描边 chip 保留自身描边 */
.book-chip-flat .v-chip.v-chip.v-chip {
  box-shadow: none !important;
  transition: filter 160ms ease;
}
.v-theme--dark .book-chip-flat .v-chip.v-chip.v-chip {
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.16) !important;
}
.book-chip-flat .v-chip.v-chip.v-chip:not(.v-chip--variant-outlined) {
  border: 0 !important;
}
.book-chip-flat .v-chip.v-chip.v-chip.v-chip--variant-outlined {
  border: 1px solid currentColor !important;
  background-color: transparent !important;
}
.book-chip-flat .v-chip.v-chip.v-chip.v-chip--link:hover {
  filter: brightness(1.08);
}

/* 标题下两列：左列评分/作者/操作，右列元数据 */
.book-detail-columns {
  display: flex;
  align-items: flex-start;
  gap: 24px;
  margin-top: 12px;
}
.book-detail-main {
  flex: 1 1 58%;
  min-width: 0;
}
.book-detail-meta {
  flex: 1 1 42%;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
@media (max-width: 599px) {
  .book-detail-columns {
    flex-direction: column;
    gap: 16px;
  }
}

.book-action-group {
  margin-top: 16px;
}
.book-action-group-label {
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: var(--at-text-secondary);
  margin-bottom: 8px;
}
.book-manage-group {
  padding-top: 14px;
  border-top: 1px solid var(--at-border);
}

.book-usage-actions,
.book-manage-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.book-usage-actions .v-chip,
.book-manage-actions .v-chip {
  margin: 0 !important;
}

.read-blocked-hint {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 8px;
  color: var(--at-text-secondary);
}
.read-login-link {
  color: var(--at-color-primary-text);
  text-decoration: none;
  font-weight: 600;
}
.read-login-link:hover {
  text-decoration: underline;
}
.sole-indicator {
  flex: 0 0 auto;
}
@media (pointer: coarse) {
  .title-actions .v-btn,
  .book-actions-toggle.v-btn {
    width: 44px !important;
    height: 44px !important;
  }
}

.book-actions-toggle {
  margin-left: 4px;
}
.book-actions-toggle.v-btn {
  background-color: var(--at-neu-bg) !important;
  box-shadow: var(--at-neu-shadow-raised-sm) !important;
  transition:
    box-shadow 180ms ease,
    transform 180ms ease,
    background-color 180ms ease;
}
.book-actions-toggle.v-btn:hover {
  box-shadow: var(--at-neu-shadow-raised) !important;
}
.book-actions-toggle.v-btn:active {
  box-shadow: var(--at-neu-shadow-inset-sm) !important;
  transform: translateY(1px);
}

.book-comments {
  /*text-indent: 2em;*/
  overflow: hidden;
  display: -webkit-box;
  line-clamp: 3;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  text-overflow: clip;
  margin-top: 6px;
  text-align: left;
}

.book-comments p {
  font-size: small;
  margin-bottom: 0;
}

h1.book-detail-title {
  line-height: inherit;
}

.v-application
  .v-chip.read-chip-grouped.read-chip-grouped.read-chip-grouped.read-chip-grouped {
  border-top-right-radius: 0 !important;
  border-bottom-right-radius: 0 !important;
}

.v-application
  .v-chip.read-format-chip.read-format-chip.read-format-chip.read-format-chip {
  border-top-left-radius: 0 !important;
  border-bottom-left-radius: 0 !important;
  border-left: 1px solid
    color-mix(in srgb, var(--at-color-on-primary) 30%, transparent);
  padding-inline: 4px;
}

/* Dialog border styles */
.dialog-border {
  border: 0px solid;
  box-shadow: var(--at-shadow-dialog) !important;
  border-radius: var(--at-radius-dialog, 12px) !important;
}

.dialog-border .v-card-title {
  border-bottom: 1px solid var(--at-border);
}

.dialog-toolbar.dialog-toolbar {
  border-radius: var(--at-radius-dialog, 12px) var(--at-radius-dialog, 12px) 0 0 !important;
  overflow: hidden;
}

.audio-error-text {
  color: var(--at-color-danger);
  font-weight: bold;
}

.book-cover-img {
  border-radius: var(--at-radius-xs);
}

.avatar {
  max-width: 80px;
  aspect-ratio: 1;
  border-radius: 50%;
  overflow: hidden;
}
.avatar .v-img__img {
  object-fit: cover !important;
}
.title-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  margin-bottom: 8px;
}
.authors-container {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.book-meta-row {
  display: block;
  margin-top: 8px;
}
.book-rating-row + .book-meta-info {
  margin-top: 4px;
}
.author-item {
  display: flex;
  flex-direction: column;
  align-items: center;
}
.author-avatar {
  width: 48px;
  max-width: 48px;
  aspect-ratio: 1;
  border-radius: 50%;
  overflow: hidden;
  margin-bottom: 4px;
}
.author-avatar .v-img__img {
  object-fit: cover !important;
  object-position: 50% 25% !important;
}

.catalog-toggle {
  display: flex;
  align-items: center;
  cursor: pointer;
  user-select: none;
  font-weight: 500;
}
.catalog-content {
  margin-top: 8px;
  font-size: 0.9rem;
  line-height: 1.7;
  max-height: 360px;
  overflow-y: auto;
}
.mynexus-section-tabs {
  display: flex;
  max-width: 100%;
  padding: 4px;
  margin: 0 auto 2px;
  border-radius: var(--at-radius-lg);
  background: var(--at-bg-subtle-strong);
}
.mynexus-section-tabs button {
  min-width: 120px;
  padding: 1px 16px;
  border: 0;
  border-radius: var(--at-radius-md);
  color: inherit;
  background: transparent;
  cursor: pointer;
  transition:
    background-color 0.2s ease,
    box-shadow 0.2s ease;
}
.mynexus-section-tabs button.active {
  background: var(--at-color-primary);
  color: var(--at-color-on-primary);
  box-shadow: var(--at-shadow-subtle);
}

.mynexus-reading-guide {
  overflow-wrap: anywhere;
  line-height: 1.75;
}
@media (max-width: 600px) {
  .mynexus-section-tabs {
    width: 100%;
  }
  .mynexus-section-tabs button {
    flex: 1;
    min-width: 0;
    padding: 8px 6px;
  }
}
</style>
