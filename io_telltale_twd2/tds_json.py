"""JSON dumps of Definitive Series files with the engine's field names, laid out like the
JSON written by the C++ tool these names come from (TelltaleD3DMeshFileV55 /
TelltaleSkeletonFile: metaHeader, d3dmeshHeader / skeleton, d3dmeshData).

Hashes (Symbol) are written as 16-digit hex strings, resolved to a name in "name" fields where
the HashDB files or a known type name give one."""

import json
import struct

from .hashdb import crc64

# Meta header class names are crc64 of the bare type name (case-insensitive)
KNOWN_TYPES = [
    'D3DMesh', 'Skeleton', 'PropertySet', 'Symbol', 'Flags', 'Transform', 'TRange<float>',
    'Skeleton::Entry', 'T3MeshData', 'T3MeshLOD', 'T3MeshBatch', 'BoundingBox', 'Sphere',
    'T3MeshMaterial', 'T3MeshBoneEntry', 'T3MaterialRequirements', 'T3MeshEffectPreload',
    'T3MeshEffectPreloadEntry', 'T3MeshEffectPreloadDynamicFeatures', 'T3GFXBuffer',
    'GFXPlatformAttributeParams', 'T3MeshLocalTransformEntry', 'T3MeshTexture',
    'T3MeshMaterialOverride', 'T3MaterialData', 'T3MaterialRuntimeProperty',
    'T3MaterialCompiledData', 'T3MaterialParameter', 'T3MaterialTexture',
    'T3MaterialPreShader', 'T3MaterialStaticParameter', 'T3MaterialPassData',
    'T3MaterialEnlightenPrecomputeParams', 'T3MaterialNestedMaterial',
    'T3MaterialTransform2D', 'T3Texture', 'Vector2', 'Vector3', 'Vector4', 'Quaternion',
    'Color', 'String', 'int', 'float', 'bool', 'long', 'uint64', 'Handle<PropertySet>',
    'Handle<T3Texture>', 'AnimOrChore', 'PhonemeTable',
]
TYPE_NAMES = {crc64(n): n for n in KNOWN_TYPES}

ATTRIBUTES = ['Position', 'Normal', 'Tangent', 'BlendWeight', 'BlendIndex', 'Color',
              'TexCoord']


def _h(v):
    return '%016x' % v


def _f(b):
    return struct.unpack('<f', struct.pack('<I', b))[0]


def meta_header(data):
    """TelltaleMetaHeaderVersion6 (also reads MSV5)."""
    ds, dbg, asz, nc = struct.unpack_from('<IIII', data, 4)
    names = []
    for i in range(nc):
        h, ver = struct.unpack_from('<QI', data, 20 + 12 * i)
        names.append({'mTypeNameCRC': _h(h), 'mVersionCRC': ver,
                      'name': TYPE_NAMES.get(h)})
    return {'mMetaStreamVersion': data[:4].decode('latin-1'),
            'mDefaultSectionChunkSize': ds, 'mDebugSectionChunkSize': dbg,
            'mAsyncSectionChunkSize': asz, 'mClassNamesLength': nc,
            'mClassNames': names}


def meta_size(data):
    return 20 + 12 * struct.unpack_from('<I', data, 16)[0]


def bytes_left(data):
    """What the C++ reader prints as 'Bytes Left To Traverse In File' (0 = parsed fully),
    from the meta header's section sizes against the file length."""
    ds, dbg, asz = struct.unpack_from('<III', data, 4)
    return len(data) - (meta_size(data) + ds + dbg + asz)


def _bbox(b):
    return {'mMin': {'x': b[0], 'y': b[1], 'z': b[2]}, 'mMax': {'x': b[3], 'y': b[4], 'z': b[5]}}


def _sphere(s):
    return {'mCenter': {'x': s[0], 'y': s[1], 'z': s[2]}, 'mRadius': s[3]}


def _batch(b):
    return {'mBoundingBox': _bbox(b.bbox), 'mBoundingSphere': _sphere(b.sphere),
            'mBatchUsage': b.flags, 'mMinVertIndex': b.vmin, 'mMaxVertIndex': b.vmax,
            'mBaseIndex': b.vstart, 'mStartIndex': b.istart, 'mNumPrimitives': b.ntri,
            'mNumIndices': b.nidx, 'mTextureIndices': b.texture_indices,
            'mMaterialIndex': b.group, 'mAdjacencyStartIndex': b.adj}


def _buffer(b):
    from .tds_mesh import GFX_FORMATS
    return {'mResourceUsage': b[0],
            'mBufferFormat': GFX_FORMATS[b[1]] if b[1] < len(GFX_FORMATS) else b[1],
            'mBufferUsage': b[2], 'mCount': b[3], 'mStride': b[4]}


def mesh_header(m, resolver=None):
    """TelltaleD3DMeshHeaderV55 as a dict."""
    from .tds_mesh import GFX_FORMATS
    from . import prop as P
    from . import tds_material as TM

    def bone(h):
        return resolver.bone(h) if resolver else _h(h)

    mats = []
    for mm in m.materials:
        e = {'mInternalResourceSymbol': _h(mm.hash), 'mInternalResourceType': _h(mm.type_hash),
             'mInternalResourceBlockSize': len(mm.body)}
        try:
            md = P.PropertySet.from_body(mm.body).material_data()
            if md is not None:
                e['T3MaterialData'] = {'mMaterialName': _h(md.name) if isinstance(md.name, int)
                                       else md.name, 'compiledShaderBytes': len(md.compiled)}
        except Exception:
            pass
        tex = mm.textures()
        if tex:
            e['textures'] = {str(k): (resolver.texture(v) if resolver else _h(v))
                             for k, v in tex.items()}
        mats.append(e)
    lods = []
    for L in m.lods:
        info = dict(zip(['mFlags', 'mVertexStateIndex', 'mNumPrimitives', 'mNumBatches',
                         'mVertexStart', 'mVertexCount', 'mTextureAtlasWidth',
                         'mTextureAtlasHeight'], L.info[:8]))
        lods.append({'mBatches0': [_batch(b) for b in L.batches],
                     'mBatches1': [_batch(b) for b in L.shadow],
                     'mVertexStreams': struct.unpack_from('<I', L.info_flags)[0],
                     'mBoundingBox': _bbox(L.bbox), 'mBoundingSphere': _sphere(L.sphere),
                     **info, 'mPixelSize': L.pixel_size, 'mDistance': L.distance,
                     'mBones': [bone(h) for h in L.bones]})
    mr = m.material_requirements
    return {
        'mName': m.name, 'mVersion': m.version, 'mToolProps': chr(m.pre[4]),
        'mLightmapGlobalScale': m.lightmap_global_scale,
        'mLightmapTexCoordVersion': m.lightmap_texcoord_version,
        'mLODParamCRC': _h(m.lod_param_crc),
        'mInternalResourcesCount': len(m.materials), 'mInternalResources': mats,
        'mToolPropsBlockSize': struct.unpack_from('<I', m.tool_props)[0],
        'mHasOcclusionData': m.has_occlusion.decode('latin-1'),
        'mOcclusionDataBlockSize': len(m.occlusion),
        'mLODs': lods,
        'mTextures_ArrayLength': struct.unpack_from('<I', m.textures_array, 4)[0]
        if len(m.textures_array) >= 8 else 0,
        'mMaterials': [{'mhMaterial': _h(g.mat_hash), 'mBaseMaterialName': _h(g.hash2),
                        'mLegacyRenderTextureProperty': _h(g.zero),
                        'mBoundingBox': _bbox(g.bbox), 'mBoundingSphere': _sphere(g.sphere),
                        'mFlags': g.tail} for g in m.groups],
        'mMaterialOverrides_ArrayLength': struct.unpack_from('<I', m.material_overrides, 4)[0]
        if len(m.material_overrides) >= 8 else 0,
        'mBones': [{'mBoneName': bone(b.hash), 'mBoundingBox': _bbox(b.bbox),
                    'mBoundingSphere': _sphere(b.sphere), 'mNumVerts': b.count}
                   for b in m.bone_bounds],
        'mLocalTransforms': [{'mTransform': {'mRot': t.rotation, 'mTrans': t.translation},
                              'mCameraFacingType': t.camera_facing}
                             for t in m.local_transforms],
        'mMaterialRequirements': {'mPasses': mr[2], 'mChannels': mr[4:6],
                                  'mInputs': mr[7:10]},
        'mVertexStreams': struct.unpack_from('<I', m.vertex_streams)[0],
        'mBoundingBox': _bbox(m.bbox), 'mBoundingSphere': _sphere(m.sphere),
        'mEndianType': m.endian_type,
        'mPositionScale': list(m.pos_scale), 'mPositionWScale': list(m.pos_wscale),
        'mPositionOffset': list(m.pos_offset),
        'mLightmapTexelAreaPerSurfaceArea': m.lightmap_texel_area,
        'mPropertyKeyBase': _h(m.property_key_base),
        'mVertexCount': m.num_verts, 'mFlags': m.vflags,
        'mMeshPreload': [{'mEffectQuality': p.quality, 'mTotalEffectCount': p.total,
                          'mEntries': [{'mEffectType': e.effect_type,
                                        'mStaticEffectFeatures': e.static_features,
                                        'mMaterialCRC': _h(e.material_crc),
                                        'mDynamicEffectFeatures': [
                                            {'mDynamicEffectFeatures': f, 'mPriority': pr}
                                            for f, pr in e.dynamic]}
                                       for e in p.entries]} for p in m.mesh_preload],
        'UNKNOWN1': m.unknown1, 'UNKNOWN2': m.unknown2,
        'mVertexCountPerInstance': m.vertex_count_per_instance,
        'mIndexBufferCount': len(m.face_buffers), 'mVertexBufferCount': len(m.vertex_buffers),
        'mAttributeCount': len(m.attrs),
        'GFXPlatformAttributeParamsArray': [
            {'mAttribute': ATTRIBUTES[a[0]] if a[0] < len(ATTRIBUTES) else a[0],
             'mFormat': GFX_FORMATS[a[1]] if a[1] < len(GFX_FORMATS) else a[1],
             'mAttributeIndex': a[2], 'mBufferIndex': a[3], 'mBufferOffset': a[4]}
            for a in m.attrs],
        'mIndexBuffers': [_buffer(b) for b in m.face_buffers],
        'mVertexBuffers': [_buffer(b) for b in m.vertex_buffers],
    }


def mesh_data(m):
    """TelltaleD3DMeshDataV55: index buffers and decoded vertex attributes (positions already
    scaled and offset)."""
    v = m.decode_vertices()
    out = {'indexBuffers': [ib.tolist() for ib in m.index_buffers]}
    groups = {'vertexPositions': ['position'], 'vertexNormals': ['normal', 'normal2'],
              'vertexTangents': ['tangent'], 'vertexBlendWeight': ['weights'],
              'vertexBlendIndex': ['bones'],
              'vertexColors': sorted(k for k in v if k.startswith('color')),
              'vertexUVs': sorted(k for k in v if k.startswith('uv'))}
    for key, names in groups.items():
        out[key] = [v[n].round(6).tolist() for n in names if n in v]
    return out


def mesh_json(path, resolver=None, include_data=False):
    from .tds_mesh import TDSMesh
    with open(path, 'rb') as f:
        data = f.read()
    m = TDSMesh.from_bytes(data)
    out = {'metaHeader': meta_header(data), 'd3dmeshHeader': mesh_header(m, resolver)}
    if include_data:
        out['d3dmeshData'] = mesh_data(m)
    out['bytesLeftInFile'] = bytes_left(data)
    return out


def skeleton_json(path, resolver=None):
    from .skl import Skeleton
    with open(path, 'rb') as f:
        data = f.read()
    s = Skeleton.from_bytes(data)

    def name(h):
        return resolver.bone(h) if resolver else _h(h)

    entries = []
    for b in s.bones:
        e = {'mJointName': name(b.hash), 'mParentName': name(b.parent_hash),
             'mParentIndex': b.parent}
        if s.version == 6:
            e['mMirrorBoneName'] = name(b.hash if b.mirror_hash is None else b.mirror_hash)
            e['mMirrorBoneIndex'] = b.mirror_index
        e.update({'mLocalPos': list(b.pos), 'mLocalQuat': list(b.rot),
                  'mRestXform': {'mRot': b.xform[:4], 'mTrans': b.xform[4:7]},
                  'mGlobalTranslationScale': b.scales[0:3],
                  'mLocalTranslationScale': b.scales[3:6],
                  'mAnimTranslationScale': b.scales[6:9],
                  'mResourceGroupMembership': {n: w for n, w in b.groups},
                  'mBoneConstraints': b.constraints(), 'mFlags': b.flags})
        entries.append(e)
    return {'metaHeader': meta_header(data),
            'skeleton': {'mEntries_ArrayLength': len(entries), 'mEntries': entries},
            'bytesLeftInFile': bytes_left(data)}


def anm_json(path, resolver=None):
    from .anm import Animation, TYPE_NAMES as ANM_TYPES, TANGENT_MODES
    with open(path, 'rb') as f:
        data = f.read()
    a = Animation.from_bytes(data)
    nm = (lambda h: resolver.bone(h)) if resolver else _h
    return {'metaHeader': meta_header(data),
            'animation': {'mVersion': a.version, 'mFlags': a.flags, 'mName': _h(a.name),
                          'mLength': a.length, 'mAdditiveMask': a.additive_mask,
                          'valueTypes': [{'type': ANM_TYPES.get(t, _h(t)), 'count': n,
                                          'version': v} for t, n, v in a.types],
                          'tracks': [{'bone': nm(h), 'relativeTranslation': tr.relative,
                                      'rotationKeys': [[t, list(q)] for t, q in tr.rot],
                                      'translationKeys': [[t, list(v)] for t, v in tr.loc]}
                                     for h, tr in a.tracks.items()]},
            'bytesLeftInFile': bytes_left(data)}


def dump(path, out_path=None, resolver=None, include_data=False):
    """Writes <file>.json next to the file (or to out_path); returns the path."""
    low = path.lower()
    if low.endswith(('.ptable', '.chore', '.scene', '.style')):
        from . import tt_formats
        d = tt_formats.describe(path, resolver)
    elif low.endswith('.anm'):
        d = anm_json(path, resolver)
    elif low.endswith('.skl'):
        d = skeleton_json(path, resolver)
    elif low.endswith('.d3dmesh'):
        d = mesh_json(path, resolver, include_data)
    else:
        raise ValueError('Only .d3dmesh, .skl, .anm, .chore, .scene, .style and .ptable '
                         'files can be dumped')
    out_path = out_path or path + '.json'
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(d, f, indent=2)
    return out_path
