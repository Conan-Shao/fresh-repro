# --use-enum-values-in-discriminator: a variant used in two discriminated unions gets the path-segment tag ('Cat') instead of the enum value

## Description

With `--use-enum-values-in-discriminator`, a variant that appears in one discriminated union gets the enum member as its tag (`Literal[PetType.cat]`). When the same variant is also a member of a second discriminated union, the tag falls back to the schema-path segment (`Literal['Cat']`), and that fallback is what ends up on the shared class. Both unions then reject the enum value.

## Steps to reproduce

`schema.yaml`:

```yaml
openapi: 3.0.0
info: {title: Discriminator with union mode, version: 1.0.0}
paths: {}
components:
  schemas:
    Cat:
      type: object
      required: [petType]
      properties:
        petType: {type: string, enum: [cat]}
        meows: {type: integer}
    Dog:
      type: object
      required: [petType]
      properties:
        petType: {type: string, enum: [dog]}
        barks: {type: number}
    Pet:
      oneOf:
        - $ref: '#/components/schemas/Cat'
        - $ref: '#/components/schemas/Dog'
      discriminator: {propertyName: petType}
    Owner:
      type: object
      properties:
        pet:
          oneOf:
            - $ref: '#/components/schemas/Cat'
            - $ref: '#/components/schemas/Dog'
          discriminator: {propertyName: petType}
```

```
datamodel-codegen --input schema.yaml --input-file-type openapi \
  --output-model-type pydantic_v2.BaseModel \
  --use-enum-values-in-discriminator --formatters builtin --disable-timestamp
```

Remove `Owner` from the schema and the output is the expected one (`petType: Literal[PetType.cat]`, `Literal[PetType1.dog]`), so only the second union changes it.

## Actual

```python
class PetType(Enum):
    cat = 'cat'


class Cat(BaseModel):
    petType: Literal['Cat']
    meows: int | None = None


class PetType1(Enum):
    dog = 'dog'


class Dog(BaseModel):
    petType: Literal['Dog']
    barks: float | None = None


class Pet(RootModel[Cat | Dog]):
    root: Cat | Dog = Field(..., discriminator='petType')


class Owner(BaseModel):
    pet: Cat | Dog | None = Field(None, discriminator='petType')
```

The tag is `'Cat'`/`'Dog'`, while the declared enums are `cat`/`dog`. The `PetType` and `PetType1` enums are now unused by the tags, and a payload with the enum member is rejected by both unions:

```python
Pet.model_validate({"petType": PetType.cat, "meows": 1})
# Input tag 'PetType.cat' found using 'petType' does not match any of the expected tags: 'Cat', 'Dog' [type=union_tag_invalid]
Owner.model_validate({"pet": {"petType": PetType.cat}})
# same error
```

With the single-union schema the same call validates: `root=Cat(petType=<PetType.cat: 'cat'>, meows=1)`.

A related case with a shared enum (`Kind: [cat, dog]` referenced from a base schema through `allOf`, one union with a `mapping` and one without) shows the same dependence on the union that is applied last: the output is either `Literal[Kind.cat]` or `Literal[Kind.Cat]`, and the latter is an `AttributeError` when the module is imported (`type object 'Kind' has no attribute 'Cat'`).

## Expected

The tag is the same for the variant whatever union is looked at, namely the enum member that matches the value (`Literal[PetType.cat]`), and does not depend on how many unions use the variant or in which order they are processed.

## Versions

- datamodel-code-generator 0.86.0 (`uvx --python 3.12 --from datamodel-code-generator==0.86.0 datamodel-codegen`): reproduced
- main at 0.86.1.dev103+g45990930f: reproduced
- pydantic 2.14.1, Python 3.12
