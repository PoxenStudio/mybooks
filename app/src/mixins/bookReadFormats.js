export default {
  computed: {
    hasTxt() {
      if (!this.book || !this.book.files) return false;
      return this.book.files.some(
        (file) => file.format.toLowerCase() === "txt",
      );
    },

    hasPDF() {
      if (!this.book || !this.book.files) return false;
      return this.book.files.some(
        (file) => file.format.toLowerCase() === "pdf",
      );
    },

    hasDjvu() {
      if (!this.book || !this.book.files) return false;
      return this.book.files.some(
        (file) => file.format.toLowerCase() === "djvu",
      );
    },

    hasCbz() {
      if (!this.book || !this.book.files) return false;
      return this.book.files.some(
        (file) => file.format.toLowerCase() === "cbz",
      );
    },

    hasFb2() {
      if (!this.book || !this.book.files) return false;
      return this.book.files.some(
        (file) => file.format.toLowerCase() === "fb2",
      );
    },

    // 与后端 EPUB_VIEWER 默认值一致：未配置时视为 MyReader
    isMyReader() {
      const sys = this.$store.state.sys || {};
      return (sys.epub_viewer || "MyReader") === "MyReader";
    },

    // 目录提取当前仅支持从 EPUB/PDF/TXT 中解析
    hasCatalogFormats() {
      if (!this.book || !this.book.files) return false;
      return this.book.files.some((file) => {
        const format = file.format.toLowerCase();
        return format === "epub" || format === "pdf" || format === "txt";
      });
    },

    // 字数统计仅支持 EPUB/TXT
    hasWordCountFormats() {
      if (!this.book || !this.book.files) return false;
      return this.book.files.some((file) => {
        const format = file.format.toLowerCase();
        return format === "epub" || format === "txt";
      });
    },

    // 将 markdown 嵌套列表（"  - 标题"）解析为带缩进层级的行，用于目录面板展示
    catalogLines() {
      if (!this.book || !this.book.catalog) return [];
      return this.book.catalog
        .split("\n")
        .filter((line) => line.trim() !== "")
        .map((line) => {
          const match = line.match(/^(\s*)-\s?(.*)$/);
          if (!match) return { depth: 0, title: line.trim() };
          return { depth: Math.floor(match[1].length / 2), title: match[2] };
        });
    },

    // 是否存在按 EPUB 阅读的格式（epub/azw3/mobi/azw/docx 均按 EPUB 处理，内部自动转换）
    hasEpubFormat() {
      if (!this.book || !this.book.files) return false;
      const formats = this.book.files.map((f) => f.format.toLowerCase());
      return ["epub", "azw3", "mobi", "azw", "docx"].some((format) =>
        formats.includes(format),
      );
    },

    needsDocxConversion() {
      if (!this.book || !this.book.files) return false;
      const formats = this.book.files.map((f) => f.format.toLowerCase());
      const hasDirect = formats.some((f) =>
        ["epub", "azw3", "mobi", "azw", "pdf"].includes(f),
      );
      return !hasDirect && formats.includes("docx");
    },

    // 可供在线阅读的格式列表，按优先级排列：EPUB > TXT > PDF > DJVU > CBZ > FB2（CBZ/FB2 仅 MyReader 支持）
    // 同时有 EPUB 与 TXT 时默认打开 EPUB，原生 TXT 阅读器放到「更多格式」菜单里
    readFormats() {
      if (!this.book) return [];
      const formats = [];
      if (this.hasEpubFormat && !this.needsDocxConversion)
        formats.push({
          key: "epub",
          label: this.$t("book.epubReader"),
          href: "/read/" + this.book.id + "?format=epub",
        });
      if (this.is_txt)
        formats.push({
          key: "txt",
          label: this.$t("book.txtReader"),
          href: "/book/" + this.book.id + "/readtxt",
        });
      // 纯 TXT 书仍额外提供转换为 EPUB 的阅读入口
      if (!this.hasEpubFormat && this.is_txt)
        formats.push({
          key: "epub",
          label: this.$t("book.epubReader"),
          href: "/read/" + this.book.id + "?format=epub",
        });
      if (this.hasPDF || this.needsDocxConversion)
        formats.push({
          key: "pdf",
          label: this.$t("book.pdfReader"),
          href: "/read/" + this.book.id + "?format=pdf",
        });
      if (this.hasDjvu)
        formats.push({
          key: "djvu",
          label: this.$t("book.djvuReader"),
          href: "/read/" + this.book.id + "?format=djvu",
        });
      if (this.hasCbz && this.isMyReader)
        formats.push({
          key: "cbz",
          label: this.$t("book.cbzReader"),
          href: "/read/" + this.book.id + "?format=cbz",
        });
      if (this.hasFb2 && this.isMyReader)
        formats.push({
          key: "fb2",
          label: this.$t("book.fb2Reader"),
          href: "/read/" + this.book.id + "?format=fb2",
        });
      return formats;
    },

    // 默认阅读格式（优先级最高的一项）
    defaultReadFormat() {
      return this.readFormats.length ? this.readFormats[0] : null;
    },

    // 除默认格式外，可在菜单中选择的其它格式
    extraReadFormats() {
      return this.readFormats.slice(1);
    },

    // 存在多个可阅读格式时，阅读按钮右侧显示格式选择菜单
    needsReadFormatChoice() {
      return this.readFormats.length > 1;
    },

    // 阅读按钮的默认跳转地址
    readHref() {
      return this.defaultReadFormat
        ? this.defaultReadFormat.href
        : "/read/" + (this.book ? this.book.id : "");
    },
  },
};
