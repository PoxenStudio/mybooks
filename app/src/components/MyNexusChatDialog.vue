<template>
  <AppDialog
    :model-value="open"
    @update:model-value="$emit('update:open', $event)"
    type="action"
    :title="$t('book.mynexusCompanion')"
    icon="mdi-forum-outline"
    color="primary"
    :dismiss-label="$t('common.close')"
    width="760"
    max-width="calc(100vw - 48px)"
    hide-footer-button
  >
    <div v-if="hasExportableMessages" class="d-flex justify-end mb-2">
      <v-btn
        size="x-small"
        variant="text"
        :disabled="mynexusChatLoading"
        @click="exportConversation"
      >
        <v-icon start size="16">mdi-download</v-icon>
        {{ $t("book.mynexusExportConversation") }}
      </v-btn>
    </div>
    <div ref="mynexusChatMessages" class="mynexus-chat-messages">
      <div
        v-for="(message, index) in mynexusMessages"
        :key="'mynexus-message-' + index"
        class="mynexus-chat-message"
        :class="
          message.role === 'user'
            ? 'mynexus-chat-user'
            : 'mynexus-chat-assistant'
        "
      >
        <div
          class="text-caption font-weight-bold mb-1"
          v-if="message.role !== 'user'"
        >
          ✴
        </div>
        <template
          v-if="
            message.role !== 'user' &&
            !message.content &&
            mynexusChatLoading &&
            index === mynexusMessages.length - 1
          "
        >
          <span class="thinking-dots"
            ><span></span><span></span><span></span
          ></span>
        </template>
        <MyNexusMarkdown
          v-else-if="message.role !== 'user'"
          class="mynexus-chat-content"
          :content="message.content"
        />
        <div v-else class="mynexus-chat-content">{{ message.content }}</div>
        <details
          v-for="(citation, citationIndex) in message.citations || []"
          :key="'mynexus-citation-' + index + '-' + citationIndex"
          class="mt-2"
        >
          <summary>
            {{ $t("book.mynexusCitation") }} {{ citationIndex + 1 }}
          </summary>
          <div class="mynexus-chat-content mt-1">{{ citation.content }}</div>
        </details>
        <div
          v-if="
            message.role !== 'user' &&
            message.content &&
            !(mynexusChatLoading && index === mynexusMessages.length - 1)
          "
          class="mynexus-chat-actions"
        >
          <v-btn
            icon
            size="x-small"
            variant="text"
            density="compact"
            :aria-label="$t(copiedIndex === index ? 'common.copied' : 'common.copy')"
            :title="$t(copiedIndex === index ? 'common.copied' : 'common.copy')"
            @click="copyMessage(index, message.content)"
          >
            <v-icon size="14">
              {{ copiedIndex === index ? "mdi-check" : "mdi-content-copy" }}
            </v-icon>
          </v-btn>
          <v-btn
            icon
            size="x-small"
            variant="text"
            density="compact"
            :aria-label="$t('book.mynexusDownloadMarkdown')"
            :title="$t('book.mynexusDownloadMarkdown')"
            @click="downloadMessage(index, message.content)"
          >
            <v-icon size="14">mdi-download</v-icon>
          </v-btn>
        </div>
      </div>
      <div v-if="mynexusChatError" class="text-error">
        {{ mynexusChatError }}
      </div>
      <div
        v-if="mynexusMessages.length === 0 && !mynexusChatLoading"
        class="text-medium-emphasis text-center py-8"
      >
        {{ $t("book.mynexusChatEmpty") }}
      </div>
    </div>
    <v-textarea
      v-model="mynexusQuestion"
      :label="$t('book.mynexusChatPlaceholder')"
      rows="2"
      auto-grow
      hide-details
      class="mt-3"
      @keydown.enter.prevent="sendMyNexusMessage"
    ></v-textarea>
    <template v-slot:actions>
      <div class="d-flex justify-center flex-grow-1">
        <v-btn
          color="primary"
          :loading="mynexusChatLoading"
          :disabled="!mynexusQuestion.trim()"
          @click="sendMyNexusMessage"
        >
          {{ $t("common.send") }}
        </v-btn>
      </div>
    </template>
  </AppDialog>
</template>

<script>
import { copyText } from "~/utils/clipboard";
import MyNexusMarkdown from "~/components/MyNexusMarkdown.vue";

export default {
  name: "MyNexusChatDialog",
  components: { MyNexusMarkdown },
  props: {
    open: { type: Boolean, default: false },
    book: { type: Object, required: true },
  },
  computed: {
    hasExportableMessages() {
      return this.mynexusMessages.some(
        (message, index) =>
          !(
            this.mynexusChatLoading &&
            index === this.mynexusMessages.length - 1
          ) && !!(message.content || "").trim(),
      );
    },
  },
  watch: {
    open(val) {
      if (val) this.loadSession();
    },
  },
  data() {
    return {
      mynexusChatLoading: false,
      mynexusChatError: "",
      mynexusQuestion: "",
      mynexusMessages: [],
      copiedIndex: null,
      copyTimer: null,
    };
  },
  beforeUnmount() {
    clearTimeout(this.copyTimer);
  },
  methods: {
    async copyMessage(index, content) {
      if (!content) return;
      const ok = await copyText(content);
      if (!ok) return;
      this.copiedIndex = index;
      clearTimeout(this.copyTimer);
      this.copyTimer = setTimeout(() => {
        this.copiedIndex = null;
      }, 1500);
    },
    safeFilename(filename) {
      const raw = String(filename || "").trim();
      const dot = raw.lastIndexOf(".");
      const ext = dot > 0 ? raw.slice(dot) : "";
      const base = dot > 0 ? raw.slice(0, dot) : raw;
      const cleaned = base
        .split("")
        .filter((ch) => ch.charCodeAt(0) >= 0x20)
        .join("")
        .replace(/[<>:"/\\|?*]/g, "_")
        .trim()
        .replace(/[. ]+$/g, "");
      const noLeadingDots = cleaned.replace(/^\.+/, "_");
      const reserved = /^(con|prn|aux|nul|com[1-9]|lpt[1-9])$/i.test(
        noLeadingDots,
      );
      const safeBase = reserved ? `${noLeadingDots}_` : noLeadingDots;
      const encoder = new TextEncoder();
      const maxBaseBytes = Math.max(1, 200 - encoder.encode(ext).length);
      let truncated = "";
      let bytes = 0;
      for (const ch of Array.from(safeBase || "ai-companion")) {
        const size = encoder.encode(ch).length;
        if (bytes + size > maxBaseBytes) break;
        truncated += ch;
        bytes += size;
      }
      return `${truncated || "ai-companion"}${ext}`;
    },
    downloadFile(filename, content) {
      if (!content) return;
      const blob = new Blob([content], {
        type: "text/markdown;charset=utf-8",
      });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = this.safeFilename(filename);
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    },
    downloadMessage(index, content) {
      if (!content) return;
      const title = this.book?.title || "book";
      const filename = `${title}-${this.$t("book.mynexusCompanion")}-${index + 1}.md`;
      this.downloadFile(filename, content);
    },
    exportConversation() {
      if (this.mynexusChatLoading) return;
      const bookTitle = this.book?.title || "book";
      const lines = [`# ${bookTitle}`, ""];
      this.mynexusMessages.forEach((message) => {
        const content = (message.content || "").trim();
        if (!content) return;
        const role =
          message.role === "user"
            ? this.$t("book.mynexusYou")
            : this.$t("book.mynexusCompanion");
        lines.push(`## ${role}`, "", content, "");
      });
      if (lines.length <= 2) return;
      const markdown = `${lines.join("\n").trimEnd()}\n`;
      this.downloadFile(
        `${bookTitle}-${this.$t("book.mynexusCompanion")}.md`,
        markdown,
      );
    },
    async loadSession() {
      this.mynexusChatError = "";
      try {
        const response = await this.$backend(
          `/book/${this.book.id}/mynexus/session`,
        );
        if (
          response.err === "mynexus.missing" ||
          response.err === "mynexus.not_ready"
        ) {
          this.$emit("update:open", false);
          this.$emit("unavailable", response.err);
          return;
        }
        if (response.err !== "ok")
          throw new Error(response.msg || this.$t("book.mynexusChatFailed"));
        this.mynexusMessages = response.messages || [];
        if (this.mynexusMessages.length === 0 && this.book?.title) {
          const greeting = `现在我们开始伴读《${this.book.title}》这本书`;
          this.mynexusQuestion = greeting;
          this.$nextTick(() => this.sendMyNexusMessage());
        }
      } catch (error) {
        this.$alert(
          "error",
          error.message || this.$t("book.mynexusChatFailed"),
        );
      }
    },
    async sendMyNexusMessage() {
      const question = this.mynexusQuestion.trim();
      if (!question || this.mynexusChatLoading) return;
      this.mynexusQuestion = "";
      this.mynexusChatError = "";
      this.mynexusMessages.push({ role: "user", content: question });
      this.mynexusMessages.push({
        role: "assistant",
        content: "",
        citations: [],
      });
      const assistant = this.mynexusMessages[this.mynexusMessages.length - 1];
      this.mynexusChatLoading = true;
      this.scrollMynexusToBottom();
      try {
        const response = await fetch(`/api/book/${this.book.id}/mynexus/chat`, {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ messages: this.mynexusMessages.slice(0, -1) }),
        });
        if (!response.ok) {
          const error = await response.json();
          throw new Error(error.msg || this.$t("book.mynexusChatFailed"));
        }
        if (!response.body) throw new Error(this.$t("book.mynexusChatFailed"));
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        let done = false;
        while (!done) {
          const chunk = await reader.read();
          done = chunk.done;
          buffer += decoder.decode(chunk.value || new Uint8Array(), {
            stream: !done,
          });
          buffer = buffer.replace(/\r\n/g, "\n");
          let boundary = buffer.indexOf("\n\n");
          while (boundary >= 0) {
            const frame = buffer.slice(0, boundary);
            buffer = buffer.slice(boundary + 2);
            const payload = frame
              .split("\n")
              .filter((line) => line.startsWith("data:"))
              .map((line) => line.slice(5).trim())
              .join("\n");
            if (payload && payload !== "[DONE]") {
              const event = JSON.parse(payload);
              if (event.error) throw new Error(event.error);
              assistant.content += event.choices?.[0]?.delta?.content || "";
              if (event.citations) assistant.citations = event.citations;
              this.scrollMynexusToBottom();
            }
            boundary = buffer.indexOf("\n\n");
          }
        }
      } catch (error) {
        this.mynexusMessages.splice(-2, 2);
        this.mynexusChatError =
          error.message || this.$t("book.mynexusChatFailed");
      } finally {
        this.mynexusChatLoading = false;
      }
    },
    scrollMynexusToBottom() {
      this.$nextTick(() => {
        const el = this.$refs.mynexusChatMessages;
        if (el) el.scrollTop = el.scrollHeight;
      });
    },
  },
};
</script>

<style scoped>
.mynexus-chat-messages {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-height: 48vh;
  min-height: 180px;
  overflow-y: auto;
}
.mynexus-chat-message {
  max-width: 92%;
  padding: 10px 14px;
  border-radius: var(--at-radius-lg);
  overflow-wrap: anywhere;
}
.mynexus-chat-user {
  align-self: flex-end;
  background: color-mix(in srgb, var(--at-color-primary) 12%, transparent);
}
.mynexus-chat-assistant {
  align-self: flex-start;
  background: color-mix(in srgb, var(--at-text-body) 12%, transparent);
}
.mynexus-chat-content {
  line-height: 1.6;
  overflow-wrap: anywhere;
  user-select: text;
}
.mynexus-chat-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 2px;
  margin-top: 4px;
  margin-right: -6px;
  margin-bottom: -4px;
}
.thinking-dots {
  display: inline-flex;
  align-items: center;
  gap: 0.25rem;
  margin: 0.35rem 0 0;
  color: inherit;
}
.thinking-dots span {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  opacity: 0.4;
  animation: thinking-bounce 1s infinite ease-in-out;
}
.thinking-dots span:nth-child(2) {
  animation-delay: 0.15s;
}
.thinking-dots span:nth-child(3) {
  animation-delay: 0.3s;
}
@keyframes thinking-bounce {
  0%,
  80%,
  100% {
    opacity: 0.4;
    transform: translateY(0);
  }
  40% {
    opacity: 1;
    transform: translateY(-3px);
  }
}
/* 与 AiChatDialog 保持一致：减少动态效果时等待圆点保持静态，
   仍以三个圆点呈现「等待中」状态 */
@media (prefers-reduced-motion: reduce) {
  .thinking-dots span {
    animation: none !important;
  }
}
@media (max-width: 600px) {
  .mynexus-chat-message {
    max-width: 100%;
  }
}
</style>
