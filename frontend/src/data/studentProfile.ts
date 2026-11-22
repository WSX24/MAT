import {
  normalizeAbilityRatings, normalizeInteractionFrequency, normalizePresentationOptions,
  normalizeReinforcementOptions, normalizeSubjectLevel, normalizeTeachingOptions, normalizeTeachingPace,
  type AbilityRating, type InteractionFrequency, type TeachingPace,
} from './profileQuestionnaire'

export interface SubjectProfile {
  subject: string
  level: string
  description: string
  ability_ratings: Record<string, AbilityRating>
}

export interface StudentProfile {
  user_id: string
  profile_revision: number
  stage: string
  grade: string
  stage_description: string
  subject_profiles: SubjectProfile[]
  teaching_preferences: string[]
  presentation_preferences: string[]
  teaching_pace: TeachingPace
  interaction_frequency: InteractionFrequency
  reinforcement_preferences: string[]
  preference_notes: string
}

export function emptyProfile(): StudentProfile {
  return { user_id: '', profile_revision: 1, stage: '', grade: '', stage_description: '', subject_profiles: [], teaching_preferences: [], presentation_preferences: [], teaching_pace: '', interaction_frequency: '', reinforcement_preferences: [], preference_notes: '' }
}

interface ProfileResponse extends Omit<StudentProfile, 'stage' | 'grade' | 'stage_description' | 'teaching_pace' | 'interaction_frequency' | 'preference_notes' | 'subject_profiles'> {
  stage: string | null
  grade: string | null
  stage_description: string | null
  teaching_pace: string | null
  interaction_frequency: string | null
  preference_notes: string | null
  subject_profiles: Array<Omit<SubjectProfile, 'level' | 'description'> & { level: string | null; description: string | null }>
}

export function profileFromResponse(data: ProfileResponse): StudentProfile {
  return {
    user_id: data.user_id, profile_revision: data.profile_revision,
    stage: data.stage ?? '', grade: data.grade ?? '', stage_description: data.stage_description ?? '',
    teaching_preferences: normalizeTeachingOptions(data.teaching_preferences),
    presentation_preferences: normalizePresentationOptions(data.presentation_preferences),
    teaching_pace: normalizeTeachingPace(data.teaching_pace),
    interaction_frequency: normalizeInteractionFrequency(data.interaction_frequency),
    reinforcement_preferences: normalizeReinforcementOptions(data.reinforcement_preferences),
    preference_notes: data.preference_notes ?? '',
    subject_profiles: data.subject_profiles.map((item) => ({
      subject: item.subject, level: normalizeSubjectLevel(item.level ?? ''), description: item.description ?? '',
      ability_ratings: normalizeAbilityRatings(item.subject, item.ability_ratings),
    })),
  }
}
