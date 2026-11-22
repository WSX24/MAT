from pathlib import Path
import json
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, EmailStr, Field, StrictStr, field_validator, model_validator

CATALOG = json.loads(Path(__file__).with_name("profile_catalog.json").read_text(encoding="utf-8"))
ShortText = Annotated[StrictStr, Field(max_length=300)]
SubjectName = Annotated[StrictStr, Field(min_length=1, max_length=24)]
AbilityRating = Annotated[int, Field(strict=True, ge=1, le=5)] | Literal["uncertain", "not_studied"] | None


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginInput(InputModel):
    email: EmailStr
    password: Annotated[StrictStr, Field(min_length=8, max_length=64)]

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value):
        if not isinstance(value, str) or len(value.strip()) > 254:
            raise ValueError("请填写有效邮箱")
        return value.strip().lower()


class RegisterInput(LoginInput):
    password_confirm: Annotated[StrictStr, Field(min_length=8, max_length=64)]

    @model_validator(mode="after")
    def confirm_password(self):
        if self.password != self.password_confirm:
            raise ValueError("两次密码不一致")
        return self


class SubjectPatch(InputModel):
    subject: SubjectName
    level: StrictStr | None = None
    description: ShortText | None = None
    ability_ratings: dict[str, AbilityRating] | None = None

    @field_validator("subject")
    @classmethod
    def trim_subject(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("科目名称不能为空")
        return value

    @field_validator("level")
    @classmethod
    def validate_level(cls, value):
        if value is not None and value not in CATALOG["subject_levels"]:
            raise ValueError("请选择有效的整体基础")
        return value

    @field_validator("ability_ratings", mode="before")
    @classmethod
    def not_null_ratings(cls, value):
        if value is None:
            raise ValueError("能力评价请使用对象，清空单项请使用 null")
        return value

    @model_validator(mode="after")
    def validate_dimensions(self):
        allowed = CATALOG["abilities"].get(self.subject, [])
        if self.ability_ratings and any(code not in allowed for code in self.ability_ratings):
            raise ValueError("包含不属于该科目的能力维度")
        return self


class ProfilePatch(InputModel):
    expected_revision: Annotated[int, Field(strict=True, ge=1)]
    stage: Literal["小学", "初中", "高中", "大学", "其他"] | None = None
    grade: Annotated[StrictStr, Field(max_length=24)] | None = None
    stage_description: Annotated[StrictStr, Field(max_length=100)] | None = None
    teaching_preferences: list[StrictStr] | None = Field(default=None, max_length=20)
    presentation_preferences: list[StrictStr] | None = Field(default=None, max_length=20)
    teaching_pace: Literal["slow", "standard", "compact"] | None = None
    interaction_frequency: Literal["key_points", "balanced", "frequent"] | None = None
    reinforcement_preferences: list[StrictStr] | None = Field(default=None, max_length=20)
    preference_notes: ShortText | None = None
    subject_profiles: list[SubjectPatch] | None = Field(default=None, max_length=30)
    removed_subjects: list[SubjectName] = Field(default_factory=list, max_length=30)

    @field_validator("teaching_preferences", "presentation_preferences", "reinforcement_preferences", mode="before")
    @classmethod
    def validate_choices(cls, value, info):
        if not isinstance(value, list) or any(not isinstance(v, str) or v not in CATALOG[info.field_name] for v in value):
            raise ValueError("请选择有效的偏好选项，清空时提交空数组")
        return list(dict.fromkeys(value))

    @field_validator("subject_profiles", mode="before")
    @classmethod
    def not_null_subjects(cls, value):
        if value is None:
            raise ValueError("科目资料请使用数组")
        return value

    @field_validator("removed_subjects")
    @classmethod
    def normalize_removals(cls, values):
        result = [value.strip() for value in values]
        if any(not value for value in result):
            raise ValueError("科目名称不能为空")
        return list(dict.fromkeys(result))

    @model_validator(mode="after")
    def unique_subjects(self):
        names = [item.subject for item in self.subject_profiles or []]
        if len(names) != len(set(names)):
            raise ValueError("同一科目不能重复提交")
        if set(names).intersection(self.removed_subjects):
            raise ValueError("同一科目不能同时修改和删除")
        return self


class UserOut(BaseModel):
    id: str
    email: str
    created_at: str


class SubjectOut(BaseModel):
    subject: str
    level: str | None
    description: str | None
    ability_ratings: dict[str, AbilityRating]
    updated_at: str | None


class ProfileOut(BaseModel):
    user_id: str
    stage: str | None
    grade: str | None
    stage_description: str | None
    teaching_preferences: list[str]
    presentation_preferences: list[str]
    teaching_pace: str | None
    interaction_frequency: str | None
    reinforcement_preferences: list[str]
    preference_notes: str | None
    subject_profiles: list[SubjectOut]
    profile_revision: int
    updated_at: str | None
