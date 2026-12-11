from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class DataField(StrictModel):
    id: str = Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    label: str = Field(min_length=1, max_length=100)
    type: Literal['text', 'multiline_text', 'integer', 'number', 'boolean', 'date', 'enum']
    required: bool = True
    options: list[str] = Field(default_factory=list, max_length=100)


class Collection(StrictModel):
    id: str = Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    label: str = Field(min_length=1, max_length=100)
    fields: list[DataField] = Field(min_length=1, max_length=30)


class Component(StrictModel):
    id: str = Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    type: Literal['heading', 'paragraph', 'form', 'table', 'metric', 'chart']
    label: str = Field(min_length=1, max_length=2000)
    collection: str | None = None
    fields: list[str] = Field(default_factory=list, max_length=30)
    operation: Literal['create', 'update', 'delete', 'sum', 'count'] | None = None
    actions: list[Literal['update', 'delete']] = Field(default_factory=list, max_length=2)
    chart_type: Literal['pie', 'bar'] | None = None
    group_by: str | None = None
    value_field: str | None = None


class AppSpec(StrictModel):
    schema_version: Literal['1.0']
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(max_length=2000)
    collections: list[Collection] = Field(min_length=1, max_length=10)
    components: list[Component] = Field(min_length=1, max_length=50)
