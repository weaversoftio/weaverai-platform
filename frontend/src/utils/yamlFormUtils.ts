import yaml from 'js-yaml'

export type FieldType =
  'string' | 'number' | 'boolean' | 'array' | 'object' | 'null'

type FormRecord = Record<string, unknown>

/** Infer a form field type from a value. */
export function inferFieldType(value: unknown): FieldType {
  if (value === null || value === undefined) {
    return 'null'
  }
  if (Array.isArray(value)) {
    return 'array'
  }
  if (typeof value === 'object') {
    return 'object'
  }
  if (typeof value === 'boolean') {
    return 'boolean'
  }
  if (typeof value === 'number') {
    return 'number'
  }
  return 'string'
}

interface SanitizeResult {
  sanitized: string
  placeholderMap: Map<string, string>
}

/**
 * Replace template variables ($VAR, ${VAR}, {{ ... }}) with quoted placeholders
 * so the result is parseable YAML, returning a map back to the originals.
 */
function sanitizeTemplateVariables(yamlString: string): SanitizeResult {
  const placeholderMap = new Map<string, string>()
  let placeholderCounter = 0
  let sanitized = yamlString

  // Replace $VAR_NAME or ${VAR_NAME} with a placeholder.
  sanitized = sanitized.replace(
    /\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?/g,
    (match) => {
      const placeholder = `__TEMPLATE_VAR_${placeholderCounter++}__`
      placeholderMap.set(placeholder, match)
      return `"${placeholder}"`
    },
  )

  // Replace {{...}} Kyverno templates with a placeholder.
  sanitized = sanitized.replace(/\{\{[^}]+\}\}/g, (match) => {
    const placeholder = `__TEMPLATE_VAR_${placeholderCounter++}__`
    placeholderMap.set(placeholder, match)
    return `"${placeholder}"`
  })

  return { sanitized, placeholderMap }
}

/** Restore template variables from placeholders in a YAML string. */
function restoreTemplateVariables(
  yamlString: string,
  placeholderMap: Map<string, string>,
): string {
  let restored = yamlString
  placeholderMap.forEach((original, placeholder) => {
    // Match: "placeholder" or 'placeholder' or placeholder
    const escaped = placeholder.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    const patterns = [
      new RegExp(`"${escaped}"`, 'g'),
      new RegExp(`'${escaped}'`, 'g'),
      new RegExp(`\\b${escaped}\\b`, 'g'),
    ]
    patterns.forEach((pattern) => {
      restored = restored.replace(pattern, original)
    })
  })
  return restored
}

/**
 * Parse a YAML string into a form-data structure. Handles nested objects,
 * arrays, template variables, and multi-document YAML. Returns null if the YAML
 * cannot be parsed even after sanitizing template variables.
 */
export function parseYamlToFormData(yamlString: string): FormRecord | null {
  if (!yamlString || yamlString.trim() === '') {
    return {}
  }

  try {
    // First, try to parse as-is.
    try {
      const documents = yaml.loadAll(yamlString)

      if (documents.length === 0) {
        return {}
      }

      // If multiple documents, wrap them in an array structure for the form.
      if (documents.length > 1) {
        return {
          documents: documents.filter(
            (doc) => doc !== null && doc !== undefined,
          ),
        }
      }

      // Single document.
      const data = documents[0]
      if (data === null || data === undefined) {
        return {}
      }

      return data as FormRecord
    } catch {
      // If parsing fails, try sanitizing template variables.
      const { sanitized, placeholderMap } =
        sanitizeTemplateVariables(yamlString)

      try {
        const documents = yaml.loadAll(sanitized)

        if (documents.length === 0) {
          return {}
        }

        // If multiple documents, wrap them in an array structure for the form.
        if (documents.length > 1) {
          const filteredDocs = documents.filter(
            (doc) => doc !== null && doc !== undefined,
          )
          const restoredDocs = filteredDocs.map((doc) =>
            restoreTemplateVariablesInObject(doc, placeholderMap),
          )
          return { documents: restoredDocs }
        }

        // Single document.
        const data = documents[0]
        if (data === null || data === undefined) {
          return {}
        }

        return restoreTemplateVariablesInObject(
          data,
          placeholderMap,
        ) as FormRecord
      } catch (secondError) {
        console.error('Error parsing YAML even after sanitizing:', secondError)
        return null
      }
    }
  } catch (error) {
    console.error('Error parsing YAML:', error)
    return null
  }
}

/** Recursively restore template variables in a parsed value. */
function restoreTemplateVariablesInObject(
  obj: unknown,
  placeholderMap: Map<string, string>,
): unknown {
  if (typeof obj === 'string') {
    let restored = obj
    placeholderMap.forEach((original, placeholder) => {
      if (restored.includes(placeholder)) {
        // Remove quotes if the placeholder was quoted.
        restored = restored.replace(`"${placeholder}"`, original)
        restored = restored.replace(placeholder, original)
      }
    })
    return restored
  } else if (Array.isArray(obj)) {
    return obj.map((item) =>
      restoreTemplateVariablesInObject(item, placeholderMap),
    )
  } else if (obj !== null && typeof obj === 'object') {
    const restored: FormRecord = {}
    for (const key in obj) {
      if (Object.hasOwn(obj, key)) {
        restored[key] = restoreTemplateVariablesInObject(
          (obj as FormRecord)[key],
          placeholderMap,
        )
      }
    }
    return restored
  }
  return obj
}

/** Set a nested value in an object using a dot-separated path (e.g. "a.b.c"). */
function setNestedValue(obj: FormRecord, path: string, value: unknown): void {
  const keys = path.split('.')
  let current: FormRecord = obj

  for (let i = 0; i < keys.length - 1; i++) {
    const key = keys[i]
    if (
      !(key in current) ||
      typeof current[key] !== 'object' ||
      Array.isArray(current[key])
    ) {
      current[key] = {}
    }
    current = current[key] as FormRecord
  }

  const lastKey = keys[keys.length - 1]
  current[lastKey] = value
}

/**
 * Convert form data back to a YAML string, preserving structure and template
 * variables from the original YAML where possible.
 */
export function convertFormDataToYaml(
  formData: FormRecord | null | undefined,
  originalYaml = '',
): string {
  if (!formData || Object.keys(formData).length === 0) {
    return ''
  }

  const dumpOptions: yaml.DumpOptions = {
    indent: 2,
    lineWidth: -1,
    noRefs: true,
    sortKeys: false,
    quotingType: '"',
    forceQuotes: false,
  }

  try {
    // Multi-document structure.
    if (formData.documents && Array.isArray(formData.documents)) {
      let placeholderMap = new Map<string, string>()

      if (originalYaml && originalYaml.trim() !== '') {
        try {
          const { placeholderMap: originalPlaceholderMap } =
            sanitizeTemplateVariables(originalYaml)
          placeholderMap = originalPlaceholderMap
        } catch {
          // If sanitization fails, continue without a placeholder map.
        }
      }

      const cleanedDocuments = formData.documents.map((doc) =>
        removeDeletedProperties(doc),
      )

      const yamlDocuments = cleanedDocuments.map((doc) => {
        let docYaml = yaml.dump(doc, dumpOptions)
        if (placeholderMap.size > 0) {
          docYaml = restoreTemplateVariables(docYaml, placeholderMap)
        }
        return docYaml.trim()
      })

      return yamlDocuments.join('\n---\n')
    }

    // Single document.
    let result: unknown = formData
    let placeholderMap = new Map<string, string>()

    if (originalYaml && originalYaml.trim() !== '') {
      try {
        const { sanitized, placeholderMap: originalPlaceholderMap } =
          sanitizeTemplateVariables(originalYaml)
        placeholderMap = originalPlaceholderMap

        const originalData = yaml.load(sanitized)
        if (originalData && typeof originalData === 'object') {
          // Merge formData into the original structure to preserve keys not in
          // the form.
          result = deepMerge(originalData as FormRecord, formData)
        }
      } catch {
        // If the original YAML is invalid, just use formData.
        result = formData
      }
    }

    const cleanedResult = removeDeletedProperties(result)
    let yamlString = yaml.dump(cleanedResult, dumpOptions)

    if (placeholderMap.size > 0) {
      yamlString = restoreTemplateVariables(yamlString, placeholderMap)
    }

    return yamlString
  } catch (error) {
    console.error('Error converting form data to YAML:', error)
    // Fallback: try a simple dump.
    try {
      return yaml.dump(formData, { indent: 2, lineWidth: -1 })
    } catch {
      return ''
    }
  }
}

/** Remove deleted properties (marked with __DELETE__) from a value. */
function removeDeletedProperties(obj: unknown): unknown {
  if (obj === null || obj === undefined) {
    return obj
  }

  if (Array.isArray(obj)) {
    return obj
      .filter((item) => item !== '__DELETE__')
      .map((item) => removeDeletedProperties(item))
  }

  if (typeof obj === 'object') {
    const cleaned: FormRecord = {}
    for (const key in obj) {
      if (
        Object.hasOwn(obj, key) &&
        (obj as FormRecord)[key] !== '__DELETE__'
      ) {
        cleaned[key] = removeDeletedProperties((obj as FormRecord)[key])
      }
    }
    return cleaned
  }

  return obj
}

/** Deep merge two objects, with the source (form data) taking precedence. */
function deepMerge(target: FormRecord, source: FormRecord): FormRecord {
  const result: FormRecord = { ...target }

  for (const key in source) {
    if (Object.hasOwn(source, key)) {
      const sourceVal = source[key]
      const targetVal = target[key]
      if (
        typeof sourceVal === 'object' &&
        sourceVal !== null &&
        !Array.isArray(sourceVal) &&
        typeof targetVal === 'object' &&
        targetVal !== null &&
        !Array.isArray(targetVal)
      ) {
        result[key] = deepMerge(
          targetVal as FormRecord,
          sourceVal as FormRecord,
        )
      } else {
        result[key] = sourceVal
      }
    }
  }

  return result
}

/** Convert a flat dot-notation object to a nested object. */
export function unflattenFormData(flatData: FormRecord): FormRecord {
  const result: FormRecord = {}

  for (const path in flatData) {
    if (Object.hasOwn(flatData, path)) {
      setNestedValue(result, path, flatData[path])
    }
  }

  return result
}

/** Convert a nested object to a flat object with dot-notation keys. */
export function flattenFormData(
  nestedData: FormRecord,
  prefix = '',
): FormRecord {
  const result: FormRecord = {}

  for (const key in nestedData) {
    if (Object.hasOwn(nestedData, key)) {
      const fullKey = prefix ? `${prefix}.${key}` : key
      const value = nestedData[key]

      if (
        value !== null &&
        typeof value === 'object' &&
        !Array.isArray(value)
      ) {
        Object.assign(result, flattenFormData(value as FormRecord, fullKey))
      } else {
        result[fullKey] = value
      }
    }
  }

  return result
}
