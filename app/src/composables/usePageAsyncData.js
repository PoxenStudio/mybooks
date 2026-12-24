import { useAsyncData } from "#app";
import { reactive, toValue, watch } from "vue";

export default async function usePageAsyncData(key, handler, options = {}) {
    const { data, error } = await useAsyncData(key, handler, {
        default: options.default || (() => ({})),
        lazy: !!options.lazy,
    });

    if (error.value) {
        throw error.value;
    }

    const pageData = reactive({ ...data.value });
    watch(data, (value) => {
        for (const property of Object.keys(pageData)) {
            delete pageData[property];
        }
        if (value && typeof value === "object") {
            Object.assign(pageData, value);
        }
    });
    watch(error, (value) => {
        if (value) {
            console.error(`Failed to load page data for "${toValue(key)}"`, value);
        }
    });

    return pageData;
}
