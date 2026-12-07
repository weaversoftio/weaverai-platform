import js from '@eslint/js'
import globals from 'globals'
import tseslint from 'typescript-eslint'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import prettier from 'eslint-config-prettier'
import i18next from 'eslint-plugin-i18next'

export default tseslint.config(
  { ignores: ['dist', 'node_modules', 'coverage'] },
  {
    files: ['**/*.{js,jsx,ts,tsx}'],
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    languageOptions: {
      ecmaVersion: 2022,
      globals: { ...globals.browser, ...globals.node },
      parserOptions: {
        ecmaFeatures: { jsx: true },
      },
    },
    plugins: {
      'react-hooks': reactHooks,
      'react-refresh': reactRefresh,
    },
    rules: {
      ...reactHooks.configs.recommended.rules,
      'react-refresh/only-export-components': [
        'warn',
        { allowConstantExport: true },
      ],
      // Migration-friendly: surface but don't fail on unused / any.
      '@typescript-eslint/no-unused-vars': [
        'warn',
        { argsIgnorePattern: '^_', varsIgnorePattern: '^_' },
      ],
      '@typescript-eslint/no-explicit-any': 'warn',
      'no-empty': ['warn', { allowEmptyCatch: true }],
    },
  },
  // No user-visible literals where text has been moved to src/i18n/locales.
  // Each stage adds its folders here.
  {
    files: [
      'src/pages/Auth/**/*.{ts,tsx}',
      'src/i18n/**/*.{ts,tsx}',
      'src/components/Layout/**/*.{ts,tsx}',
      'src/components/Feedback/**/*.{ts,tsx}',
      'src/components/GlobalSearch/**/*.{ts,tsx}',
      'src/components/Attention/**/*.{ts,tsx}',
    ],
    ignores: ['**/*.test.{ts,tsx}'],
    plugins: { i18next },
    rules: {
      'i18next/no-literal-string': [
        'error',
        {
          mode: 'jsx-only',
          'jsx-attributes': {
            // Attributes that are not shown to people.
            exclude: [
              'className',
              'style',
              'type',
              'key',
              'id',
              'width',
              'height',
              'href',
              // `to` is a route target, not visible text, in every lint-covered folder.
              'to',
              'src',
              'name',
              'role',
              'htmlFor',
              'autoComplete',
              'inputMode',
              'loading',
              'dir',
              'lang',
              'value',
              'target',
              'rel',
              'data-1p-ignore',
              'data-lpignore',
              'data-bwignore',
              'data-form-type',
              'aria-describedby',
              'aria-controls',
              'aria-activedescendant',
              'aria-haspopup',
              'aria-expanded',
              'aria-pressed',
              'aria-selected',
              'aria-invalid',
              'aria-required',
              'aria-hidden',
              'aria-labelledby',
              'tabIndex',
            ],
          },
          words: { exclude: ['[^A-Za-z\\u0590-\\u05FF]+'] },
        },
      ],
    },
  },
  prettier,
)
