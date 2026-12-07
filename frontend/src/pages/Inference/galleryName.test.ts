import { describe, expect, it } from 'vitest'
import { validateGalleryK8sName } from './galleryName'

describe('validateGalleryK8sName', () => {
  it('accepts a kubernetes-safe slug', () => {
    expect(validateGalleryK8sName('qwen-32b')).toBeNull()
    expect(validateGalleryK8sName('bge-m3')).toBeNull()
  })

  it('rejects reserved, too long, and hyphen-edge names', () => {
    expect(validateGalleryK8sName('imports')).toMatch(/reserved/i)
    expect(validateGalleryK8sName('.imports')).toMatch(/dot/i)
    expect(validateGalleryK8sName('a'.repeat(64))).toMatch(/63/)
    expect(validateGalleryK8sName('-leading')).toMatch(/lowercase/i)
    expect(validateGalleryK8sName('trailing-')).toMatch(/lowercase/i)
  })
})
