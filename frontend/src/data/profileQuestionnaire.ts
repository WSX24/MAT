// Shared questionnaire wording and legacy preview mappings.
export const learningStages = ['小学', '初中', '高中', '大学', '其他']

export const gradesByStage: Readonly<Record<string, readonly string[]>> = {
  小学: ['一年级', '二年级', '三年级', '四年级', '五年级', '六年级'],
  初中: ['初一', '初二', '初三'],
  高中: ['高一', '高二', '高三'],
  大学: ['大一', '大二', '大三', '大四', '研究生'],
}

export const defaultSubjects = ['语文', '数学', '英语', '物理', '化学', '生物', '思想政治', '历史', '地理']

export type AbilityRating = 1 | 2 | 3 | 4 | 5 | 'uncertain' | 'not_studied' | null
export interface AbilityDimension { code: string; title: string; description: string }
export const abilityLevels = [
  { value: 1, label: '很弱', description: '经常遇到困难，需要详细讲解' },
  { value: 2, label: '较弱', description: '能理解一部分，但经常需要提示' },
  { value: 3, label: '中等', description: '基础内容基本能完成，复杂内容需要帮助' },
  { value: 4, label: '较强', description: '大多数已学内容可以独立完成' },
  { value: 5, label: '很强', description: '掌握比较熟练，也能尝试综合应用' },
] as const

const subjectAbilities: Readonly<Record<string, readonly AbilityDimension[]>> = {
  语文: [
    { code: 'language_use', title: '语言理解与运用', description: '理解词句含义，并准确使用语言。' },
    { code: 'reading_information', title: '阅读信息提取', description: '抓住主要内容，筛选并概括信息。' },
    { code: 'analysis_argumentation', title: '分析与论证', description: '理解文章结构、观点和论据的关系。' },
    { code: 'literary_appreciation', title: '文学鉴赏', description: '结合文本理解形象、情感和表达效果。' },
    { code: 'expression_writing', title: '表达与写作', description: '组织材料，有条理地表达观点与感受。' },
  ],
  数学: [
    { code: 'calculation', title: '运算与变形', description: '完成计算、化简、解方程和公式变形。' },
    { code: 'logical_reasoning', title: '逻辑推理', description: '理解证明过程，说明每一步的依据。' },
    { code: 'abstraction', title: '抽象理解', description: '理解数学概念，发现不同问题的共同规律。' },
    { code: 'spatial_visualization', title: '图形与空间理解', description: '借助图像和几何图形理解数量关系。' },
    { code: 'modeling', title: '数学建模', description: '将实际问题转成变量、方程或函数。' },
    { code: 'data_probability', title: '数据与概率分析', description: '理解统计图表、概率和数据结论。' },
  ],
  英语: [
    { code: 'vocabulary_grammar', title: '词汇与语法运用', description: '在语境中理解、使用词汇和语法。' },
    { code: 'reading', title: '阅读理解', description: '理解关键信息、长句和篇章关系。' },
    { code: 'listening', title: '听力理解', description: '听懂关键信息及说话意图。' },
    { code: 'speaking', title: '口语表达', description: '围绕话题表达自己的意思并进行交流。' },
    { code: 'writing', title: '书面表达', description: '组织连贯、准确的句子和篇章。' },
  ],
  物理: [
    { code: 'concepts', title: '概念理解', description: '理解物理量、规律及其适用条件。' },
    { code: 'modeling', title: '模型建构', description: '确定研究对象，合理简化实际情境。' },
    { code: 'process_analysis', title: '过程与关系分析', description: '分析受力、运动过程及物理量之间的关系。' },
    { code: 'mathematical_tools', title: '数学工具运用', description: '利用公式、方程和图像解决物理问题。' },
    { code: 'experimental_evidence', title: '实验与证据分析', description: '控制变量、处理数据并判断实验结论。' },
  ],
  化学: [
    { code: 'macro_micro', title: '宏观与微观联系', description: '将现象与粒子结构、运动和变化联系起来。' },
    { code: 'symbols_equations', title: '符号与方程式运用', description: '理解化学式、方程式并完成相关计算。' },
    { code: 'reaction_reasoning', title: '性质与反应推理', description: '依据结构、性质和反应规律作出判断。' },
    { code: 'experimental_analysis', title: '实验设计与分析', description: '理解步骤、现象、操作目的及误差。' },
    { code: 'application', title: '知识联系与应用', description: '联系物质、反应和能量等知识解释实际问题。' },
  ],
  生物: [
    { code: 'concepts_processes', title: '概念与过程理解', description: '理解生命活动的概念、步骤及条件。' },
    { code: 'structure_function', title: '结构与功能联系', description: '理解某种结构与相应功能的关系。' },
    { code: 'systems', title: '系统与关系分析', description: '分析细胞、个体和生态系统等不同层次的联系。' },
    { code: 'experimental_evaluation', title: '实验设计与评价', description: '识别变量、设置对照并评价实验结论。' },
    { code: 'data_interpretation', title: '图表与数据解读', description: '理解曲线、示意图、遗传图谱和实验数据。' },
  ],
  思想政治: [
    { code: 'concepts_principles', title: '概念与原理理解', description: '区分、联系教材中的概念与原理。' },
    { code: 'material_information', title: '材料信息提取', description: '从材料或案例中找出关键问题。' },
    { code: 'context_application', title: '原理与情境联系', description: '用相关知识解释具体情境。' },
    { code: 'argumentation', title: '分析与论证', description: '用材料和所学知识支持观点。' },
    { code: 'expression', title: '表达组织', description: '围绕问题形成清晰、有层次的回答。' },
  ],
  历史: [
    { code: 'time_space', title: '时空与历史脉络', description: '将事件放入相应时间、地点和发展过程。' },
    { code: 'source_interpretation', title: '史料解读', description: '理解内容，辨别来源、立场和使用局限。' },
    { code: 'causality_comparison', title: '因果与比较分析', description: '分析事件原因、影响及不同事件的异同。' },
    { code: 'historical_explanation', title: '历史解释', description: '结合时代背景理解人物选择和历史变化。' },
    { code: 'evidence_expression', title: '证据论证与表达', description: '用史实支持观点并组织完整解释。' },
  ],
  地理: [
    { code: 'maps_space', title: '地图与空间理解', description: '读懂位置、方向、分布和空间联系。' },
    { code: 'process_analysis', title: '地理过程分析', description: '理解地理过程及其形成原因。' },
    { code: 'regional_analysis', title: '区域综合分析', description: '结合自然与人文因素认识一个地区。' },
    { code: 'data_interpretation', title: '图表与数据解读', description: '分析地图、统计图、剖面图和等值线。' },
    { code: 'inquiry_application', title: '情境应用与探究', description: '解释实际现象，分析方案和调查材料。' },
  ],
}

export function getSubjectAbilities(subject: string): readonly AbilityDimension[] {
  return Object.hasOwn(subjectAbilities, subject) ? subjectAbilities[subject]! : []
}

export function normalizeAbilityRatings(subject: string, value: unknown): Record<string, AbilityRating> {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
  const raw = value as Record<string, unknown>
  return Object.fromEntries(getSubjectAbilities(subject).flatMap(({ code }) => {
    const rating = raw[code]
    return rating === null || rating === 'uncertain' || rating === 'not_studied'
      || (typeof rating === 'number' && Number.isInteger(rating) && rating >= 1 && rating <= 5)
      ? [[code, rating as AbilityRating]] : []
  }))
}

export function abilityRatingLabel(rating: AbilityRating | undefined): string {
  if (rating === 'uncertain') return '暂不确定'
  if (rating === 'not_studied') return '尚未接触'
  return abilityLevels.find((level) => level.value === rating)?.label ?? '未填写'
}
export const subjectLevels = [
  '刚开始接触',
  '学过一些，但还不熟悉',
  '基础比较熟悉，想进一步学习',
]

export const teachingOptions = [
  { title: '先举例，再讲原理', description: '先看具体问题，再理解概念。' },
  { title: '先看整体框架，再展开细节', description: '先知道这节课要解决什么。' },
  { title: '过程一步步讲清楚', description: '推导、解题时解释每一步。' },
  { title: '多用生活中的类比', description: '用熟悉的事物解释抽象知识。' },
  { title: '多解释“为什么”', description: '帮助理解知识之间的联系。' },
]

export const presentationOptions = [
  '配合示意图、流程图理解',
  '例题保留完整的解题步骤',
  '重点、公式和易错点明确标出',
  '每页少一些内容，分步展示',
  '相近概念放在一起对比',
  '每个知识点后有简短小结',
]

export const paceOptions = [
  { value: 'slow', label: '慢一些', description: '留出理解和思考时间。' },
  { value: 'standard', label: '正常推进', description: '重点处适当停留。' },
  { value: 'compact', label: '紧凑一些', description: '熟悉内容简要带过。' },
] as const
export type TeachingPace = typeof paceOptions[number]['value'] | ''

export const interactionOptions = [
  { value: 'key_points', label: '少一些', description: '只在关键知识点提问。' },
  { value: 'balanced', label: '适当穿插提问', description: '在讲解过程中适当交流。' },
  { value: 'frequent', label: '多一些', description: '通过问答帮助理解。' },
] as const
export type InteractionFrequency = typeof interactionOptions[number]['value'] | ''

export const reinforcementOptions = [
  '用几句话总结',
  '回顾关键公式及适用条件',
  '看一道典型例题',
  '尝试一道简短练习',
  '对比常见错误与正确做法',
]

export function normalizeTeachingPace(value: unknown): TeachingPace {
  return paceOptions.some((option) => option.value === value) ? value as TeachingPace : ''
}

export function normalizeInteractionFrequency(value: unknown): InteractionFrequency {
  return interactionOptions.some((option) => option.value === value) ? value as InteractionFrequency : ''
}

export function normalizeReinforcementOptions(values: string[]): string[] {
  return [...new Set(values.filter((value) => reinforcementOptions.includes(value)))]
}

const oldLevels = new Map([
  ['刚入门', subjectLevels[0]!],
  ['有些基础', subjectLevels[1]!],
  ['比较熟悉', subjectLevels[2]!],
])
const oldTeachingOptions = new Map([
  ['一步一步推导', '过程一步步讲清楚'],
  ['多用生活类比', '多用生活中的类比'],
  ['先讲全貌，再看细节', '先看整体框架，再展开细节'],
])
const oldPresentationOptions = new Map([
  ['多用图示', '配合示意图、流程图理解'],
  ['例题步骤完整', '例题保留完整的解题步骤'],
  ['重点清晰标注', '重点、公式和易错点明确标出'],
  ['每页内容少一点', '每页少一些内容，分步展示'],
])

export function normalizeSubjectLevel(value: string): string {
  return oldLevels.get(value) ?? value
}

export function normalizeTeachingOptions(values: string[]): string[] {
  return [...new Set(values.map((value) => oldTeachingOptions.get(value) ?? value))]
}

export function normalizePresentationOptions(values: string[]): string[] {
  return [...new Set(values.map((value) => oldPresentationOptions.get(value) ?? value))]
}
