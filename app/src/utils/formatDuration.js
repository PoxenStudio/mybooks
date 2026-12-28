export function formatEta(seconds, t) {
    if (seconds === null || seconds === undefined || !Number.isFinite(Number(seconds))) {
        return t("book.explore.eta.calculating");
    }
    const total = Math.max(0, Math.round(Number(seconds)));
    if (total < 60) return t("book.explore.eta.seconds", { n: total });
    if (total < 3600) {
        const m = Math.floor(total / 60);
        const s = total % 60;
        return s === 0
            ? t("book.explore.eta.minutes", { m })
            : t("book.explore.eta.minutesSeconds", { m, s });
    }
    if (total < 86400) {
        const h = Math.floor(total / 3600);
        const m = Math.floor((total % 3600) / 60);
        return m === 0
            ? t("book.explore.eta.hours", { h })
            : t("book.explore.eta.hoursMinutes", { h, m });
    }
    const days = Math.floor(total / 86400);
    if (days >= 7) return t("book.explore.eta.moreThanDays");
    const hours = Math.floor((total % 86400) / 3600);
    return t("book.explore.eta.daysHours", { d: days, h: hours });
}
