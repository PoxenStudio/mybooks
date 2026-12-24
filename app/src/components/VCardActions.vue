<template>
    <component :is="tag" class="v-card-actions">
        <slot></slot>
    </component>
</template>

<script>
export default {
    name: "VCardActions",
    props: {
        tag: { type: String, default: "div" },
    },
};
</script>
