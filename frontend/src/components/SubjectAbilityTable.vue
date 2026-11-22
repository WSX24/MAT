<script setup lang="ts">
import { computed } from 'vue'
import { abilityLevels, abilityRatingLabel, getSubjectAbilities, type AbilityRating } from '../data/profileQuestionnaire'

const props = defineProps<{
  subject: string
  ratings: Record<string, AbilityRating>
  readonly?: boolean
}>()
const emit = defineEmits<{ 'update:ratings': [value: Record<string, AbilityRating>] }>()
const dimensions = computed(() => getSubjectAbilities(props.subject))

function update(code: string, value: AbilityRating) {
  emit('update:ratings', { ...props.ratings, [code]: value })
}

function chooseOther(code: string, event: Event) {
  const value = (event.target as HTMLSelectElement).value
  update(code, value === 'uncertain' || value === 'not_studied' ? value : null)
}
</script>

<template>
  <details v-if="dimensions.length" class="ability-details">
    <summary>能力程度自评<span>选填</span></summary>
    <template v-if="readonly">
      <dl class="ability-results">
        <div v-for="dimension in dimensions" :key="dimension.code">
          <dt>{{ dimension.title }}</dt>
          <dd>{{ abilityRatingLabel(ratings[dimension.code]) }}</dd>
        </div>
      </dl>
    </template>
    <template v-else>
      <p class="ability-hint">请根据已经学过的内容评价自己。以下维度以高中学习情境为参考；没有学过或暂时不确定，可以在“其他”中选择，也可以留空。</p>
      <details class="scale-help">
        <summary>查看五档程度说明</summary>
        <ul><li v-for="level in abilityLevels" :key="level.value"><strong>{{ level.label }}</strong>：{{ level.description }}</li></ul>
      </details>
      <table class="ability-table">
        <caption class="sr-only">{{ subject }}能力程度自评，每项单选</caption>
        <thead><tr><th scope="col">能力维度</th><th v-for="level in abilityLevels" :key="level.value" scope="col">{{ level.label }}</th><th scope="col">其他</th></tr></thead>
        <tbody>
          <tr v-for="dimension in dimensions" :key="dimension.code">
            <th scope="row"><span>{{ dimension.title }}</span><small>{{ dimension.description }}</small></th>
            <td v-for="level in abilityLevels" :key="level.value">
              <label :title="level.description">
                <input type="radio" :name="subject + '-ability-' + dimension.code" :value="level.value"
                  :checked="ratings[dimension.code] === level.value"
                  :aria-label="subject + '，' + dimension.title + '，' + level.label"
                  @change="update(dimension.code, level.value)">
                <span class="mobile-level" aria-hidden="true">{{ level.label }}</span>
              </label>
            </td>
            <td class="ability-other">
              <span class="mobile-other" aria-hidden="true">其他 / 清除评价</span>
              <select :value="typeof ratings[dimension.code] === 'number' ? 'rated' : (ratings[dimension.code] ?? '')"
                :aria-label="subject + '，' + dimension.title + '，其他状态或清除评价'"
                @change="chooseOther(dimension.code, $event)">
                <option v-if="typeof ratings[dimension.code] === 'number'" value="rated" disabled>已选程度</option>
                <option value="">未填写</option>
                <option value="uncertain">暂不确定</option>
                <option value="not_studied">尚未接触</option>
              </select>
            </td>
          </tr>
        </tbody>
      </table>
    </template>
  </details>
</template>

<style scoped>
.ability-details { margin-top: 20px; color: #333; }
.ability-details > summary { width: fit-content; font-size: 12px; cursor: pointer; line-height: 1.8; }
.ability-details > summary span { margin-left: 8px; color: #999; font-size: 11px; }
.ability-hint { margin-top: 12px; font-size: 12px; color: #777; line-height: 1.8; }
.scale-help { margin: 10px 0 14px; font-size: 11px; color: #777; line-height: 1.8; }
.scale-help summary { width: fit-content; cursor: pointer; }
.scale-help ul { padding-left: 18px; margin-top: 8px; }
.scale-help strong { font-weight: 500; }
.ability-table { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: 12px; }
.ability-table th, .ability-table td { border-bottom: 1px solid #eee; padding: 12px 2px; text-align: center; font-weight: 400; }
.ability-table thead th { color: #777; font-size: 11px; padding-top: 7px; }
.ability-table th:first-child { width: 29%; text-align: left; padding-right: 9px; }
.ability-table th:last-child { width: 88px; }
.ability-table tbody th > span { display: block; font-weight: 500; line-height: 1.6; }
.ability-table small { display: block; margin-top: 5px; font-size: 11px; color: #888; line-height: 1.7; }
.ability-table label { display: flex; align-items: center; justify-content: center; min-height: 36px; width: 100%; cursor: pointer; }
.ability-table input { width: 15px; height: 15px; margin: 0; accent-color: #7252bd; }
.ability-table select { width: 100%; min-width: 0; padding: 6px 2px; background: #fff; border: 1px solid #dedee3; border-radius: 4px; color: #666; font: inherit; font-size: 11px; }
.mobile-level, .mobile-other { display: none; }
.ability-results { display: grid; gap: 12px; margin-top: 14px; font-size: 12px; }
.ability-results > div { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 16px; }
.ability-results dt { color: #777; }
.ability-results dd { margin: 0; }
:is(input, select, summary):focus-visible { outline: 2px solid #987dbe; outline-offset: 3px; }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
@media (max-width: 600px) {
  .ability-table, .ability-table tbody { display: block; }
  .ability-table thead { display: none; }
  .ability-table tr { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); padding: 14px 0; border-bottom: 1px solid #eee; }
  .ability-table th, .ability-table td { border: 0; padding: 3px 0; }
  .ability-table th:first-child { width: auto; grid-column: 1 / -1; padding-right: 0; margin-bottom: 9px; }
  .ability-table label { flex-direction: column; gap: 7px; min-height: 54px; font-size: 11px; }
  .mobile-level, .mobile-other { display: inline; }
  .ability-table .ability-other { grid-column: 1 / -1; display: flex; align-items: center; justify-content: space-between; gap: 12px; padding-top: 11px; font-size: 11px; color: #888; }
  .ability-table select { width: 110px; padding: 7px; }
}
</style>
