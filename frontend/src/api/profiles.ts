import { apiRequest } from './client'
import { profileFromResponse, type StudentProfile } from '../data/studentProfile'

export async function fetchProfile(): Promise<StudentProfile> {
  return profileFromResponse(await apiRequest('/me/profile'))
}

export async function saveProfile(profile: StudentProfile, originalSubjects: string[]): Promise<StudentProfile> {
  const selected = new Set(profile.subject_profiles.map((item) => item.subject))
  const nullable = (value: string) => value || null
  return profileFromResponse(await apiRequest('/me/profile', 'PATCH', {
    expected_revision: profile.profile_revision,
    stage: nullable(profile.stage), grade: nullable(profile.grade), stage_description: nullable(profile.stage_description),
    teaching_preferences: profile.teaching_preferences, presentation_preferences: profile.presentation_preferences,
    teaching_pace: nullable(profile.teaching_pace), interaction_frequency: nullable(profile.interaction_frequency),
    reinforcement_preferences: profile.reinforcement_preferences, preference_notes: nullable(profile.preference_notes),
    subject_profiles: profile.subject_profiles.map((item) => ({ ...item, level: nullable(item.level), description: nullable(item.description) })),
    removed_subjects: originalSubjects.filter((subject) => !selected.has(subject)),
  }, { 'X-Expected-User': profile.user_id }))
}
