<template>
    <v-card
        class="resource-card"
        @click="openLink"
        role="button"
        tabindex="0"
        @keydown.enter.prevent="openLink"
        @keydown.space.prevent="openLink"
    >
        <v-card-text class="d-flex align-center pa-4">
            <!-- Left: Icon -->
            <div class="resource-card__icon-wrap mr-4" @click.stop="openLink">
                <img
                    v-if="icon"
                    :src="icon"
                    :alt="title"
                    class="resource-card__image"
                >
                <v-icon v-else size="40">
                    {{ 'mdi-open-in-new' }}
                </v-icon>
            </div>

            <!-- Right: Title + Description -->
            <div class="resource-card__content d-flex flex-column justify-center flex-grow-1 overflow-hidden"
                :class="{ 'justify-center': !description }"
                @click.stop="openLink"
            >
                <div class="resource-card__title text-subtitle-1 font-weight-bold text-truncate">
                    {{ title }}
                </div>
                <div
                    v-if="description"
                    class="resource-card__description text-body-2 mt-1"
                >
                    {{ description }}
                </div>
            </div>
            <v-icon class="ml-2 resource-card__arrow" size="20">
                mdi-chevron-right
            </v-icon>
        </v-card-text>
    </v-card>
</template>

<script>
export default {
    name: 'ResourceCard',
    props: {
        icon: {
            type: String,
            default: ''
        },
        title: {
            type: String,
            required: true
        },
        description: {
            type: String,
            default: ''
        },
        link: {
            type: String,
            required: true
        }
    },
    methods: {
        openLink() {
            if (this.link) {
                window.open(this.link, '_blank', 'noopener,noreferrer');
            }
        }
    }
};
</script>

<style scoped>
.resource-card {
    cursor: pointer;
    border-radius: var(--at-radius-card, 12px) !important;
    border: 1px solid var(--at-border) !important;
    box-shadow: var(--at-shadow-subtle) !important;
    transition: transform 0.2s ease, box-shadow 0.2s ease !important;
}

.resource-card:hover {
    transform: translateY(-3px);
    box-shadow: var(--at-shadow-panel) !important;
}

.resource-card:active {
    transform: translateY(-1px);
    box-shadow: var(--at-shadow-subtle) !important;
}

.resource-card__icon-wrap {
    flex-shrink: 0;
    width: 56px;
    height: 56px;
    border-radius: var(--at-radius-lg);
    background: color-mix(in srgb, var(--at-color-primary) 10%, transparent);
    color: var(--at-text-primary);
    display: flex;
    align-items: center;
    justify-content: center;
}

.resource-card__image {
    width: 40px;
    height: 40px;
    object-fit: contain;
    display: block;
}

.resource-card__content {
    min-width: 0;
}

.resource-card__title {
    line-height: 1.3;
}

.resource-card__description {
    color: var(--at-text-secondary);
    display: -webkit-box;
    line-clamp: 2;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
    line-height: 1.5;
}

.resource-card__arrow {
    flex-shrink: 0;
    color: var(--at-text-secondary);
    opacity: 0.5;
    transition: opacity 0.2s ease, transform 0.2s ease;
}

.resource-card:hover .resource-card__arrow {
    opacity: 1;
    transform: translateX(2px);
}
</style>
