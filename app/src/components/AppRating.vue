<template>
  <v-rating
    :model-value="modelValue"
    :length="length"
    :readonly="readonly"
    :density="density"
    :half-increments="halfIncrements"
    @update:model-value="$emit('update:modelValue', $event)"
  >
    <template #item="props">
      <span
        class="rating-star"
        :class="[sizeClass, props.isFilled || props.isHovered ? 'rating-star--full' : 'rating-star--empty']"
      ></span>
    </template>
  </v-rating>
</template>

<script>
export default {
  name: "AppRating",
  props: {
    modelValue: {
      type: [Number, String],
      default: 0,
    },
    length: {
      type: [Number, String],
      default: 5,
    },
    readonly: {
      type: Boolean,
      default: false,
    },
    density: {
      type: String,
      default: "compact",
    },
    size: {
      type: String,
      default: "default",
    },
    halfIncrements: {
      type: Boolean,
      default: false,
    },
  },
  emits: ["update:modelValue"],
  computed: {
    sizeClass() {
      if (this.size === "small") return "rating-star--sm";
      if (this.size === "large") return "rating-star--lg";
      return "";
    },
  },
};
</script>

<style>
.rating-star {
  display: inline-block;
  width: 1em;
  height: 1em;
  margin: 0 2px;
  font-size: 24px;
  background-color: currentColor;
  -webkit-mask: url("/icons/star.svg") center / contain no-repeat;
  mask: url("/icons/star.svg") center / contain no-repeat;
  /* 源 SVG 的 viewBox 内四周有 3%~5% 留白，放大蒙版让星形真正占满盒子 */
  -webkit-mask-size: 108% 108%;
  mask-size: 108% 108%;
}
.rating-star--sm {
  font-size: 18px;
}
.rating-star--lg {
  font-size: 30px;
}
.rating-star--full {
  -webkit-mask-image: url("/icons/star-filled.svg");
  mask-image: url("/icons/star-filled.svg");
  color: #ffd600;
}
.rating-star--empty {
  color: #bdbdbd;
}
</style>
