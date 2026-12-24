export function readToken(name, fallback = '') {
    if (typeof window === 'undefined' || typeof document === 'undefined') return fallback;
    const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return value || fallback;
}

export function chartThemeTokens() {
    return {
        text: readToken('--at-text-secondary', '#5d5b54'),
        textStrong: readToken('--at-text-primary', '#1a1a1a'),
        grid: readToken('--at-border', '#e5e3df'),
        border: readToken('--at-border-strong', '#c8c4be'),
        tooltipBg: readToken('--at-bg-elevated', '#ffffff'),
        tooltipText: readToken('--at-text-primary', '#1a1a1a'),
        tooltipBorder: readToken('--at-border', '#e5e3df'),
        primary: readToken('--at-color-primary', '#1976D2'),
    };
}
