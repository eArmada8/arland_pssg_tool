# Tool to manipulate Atelier Rorona DX models in .PSSG.gz format.  Dumps meshes for
# import into Blender.  Thank you to ptasev, author of Ego-PSSG-Editor, for insights into
# the structure of the pssg format.
#
# Usage:  Run by itself without commandline arguments and it will read every model it
# finds in the folder and output textures, fmt / ib / vb files and glTF files (experimental).
# It can also extract .g1t files out of .pssg files in Atelier Rorona.
#
# For command line options (including option to dump vertices), run:
# /path/to/python3 arland_unpack_pssg.py --help
#
# Requires numpy, which can be installed by:
# /path/to/python3 -m pip install numpy
#
# Requires lib_fmtibvb.py, put in the same directory.
#
# GitHub eArmada8/arland_pssg_tool

try:
    import struct, copy, json, numpy, math, glob, os, sys
    from lib_fmtibvb import *
except ModuleNotFoundError as e:
    print("Python module missing! {}".format(e.msg))
    input("Press Enter to abort.")
    raise

def read_string (f):
    len_, = struct.unpack(">I", f.read(4))
    str_ = f.read(len_).decode('latin-1')
    return str_

def read_attr_val (f):
    id_, len_ = struct.unpack(">2I", f.read(8))
    val = f.read(len_)
    return {id_: val}

def read_attr_type (f):
    id_, = struct.unpack(">I", f.read(4))
    str_ = read_string (f)
    return {id_: str_}

def read_node_type (f):
    id_, = struct.unpack('>I', f.read(4))
    node_type = read_string(f)
    n_attr_count, = struct.unpack('>I', f.read(4))
    n_attr_types = {}
    for _ in range(n_attr_count):
        n_attr_types.update(read_attr_type(f))
    return ({id_: {'node_type': node_type, 'attr': {x:False for x in list(n_attr_types.values())}}}, n_attr_types)

def attr_decode (val, type_):
    if type_ in ['scale', 'up']:
        return(list(struct.unpack(">3f", val)))
    elif len(val) <= 4:
        return(int().from_bytes(val, 'big'))
    else:
        size, str_ = int().from_bytes(val[0:4], 'big'), val[4:].decode('latin-1')
        if size == len(str_):
            return(str_)
        else:
            print("Unknown type: {}".format(type_))
            return val

def read_node (f, node_types, attr_types):
    node_type, size = struct.unpack('>2I', f.read(8))
    node = copy.deepcopy(node_types[node_type])
    node['start'] = f.tell()
    node['end'] = node['start'] + size
    node['children'] = []
    attr_size, = struct.unpack('>I', f.read(4))
    while f.tell() < node['start'] + attr_size:
        attr_val = read_attr_val(f)
        node['attr'].update({attr_types[key]:attr_decode(attr_val[key],attr_types[key])
            for key in attr_val})
    return node

def parse_pssg (f):
    f.seek(0)
    magic = f.read(4)
    if magic == b'PSSG':
        size, attr_type_count, node_type_count = struct.unpack('>3I', f.read(12))
        attr_types = {}
        node_types = {}
        for _ in range(node_type_count):
            node_type, n_attr = read_node_type(f)
            attr_types.update(n_attr)
            node_types.update(node_type)
        #Nodes
        nodes = []
        while f.tell() < (size + 8):
            node = read_node(f, node_types, attr_types)
            if node['attr'] == {} or node['node_type'] in ['SHADERINPUT']: # Blocks with binary blobs
                f.seek(node['end'])
            nodes.append(node)
        # Assign parents
        for i in range(len(nodes)):
            j=-1
            for j in range(i-1,-1,-1):
                if nodes[i]['start'] > nodes[j]['start'] and nodes[i]['end'] <= nodes[j]['end']:
                    break
            if j >= 0:
                nodes[j]['children'].append(i)
        return (nodes)
    else:
        print("Not PSSG!")
        return ([])

def obtain_hierarchy_list (f, nodes, omit_dds_nodes = True):
    # Recursive function to read all the nodes
    def read_skel_node (nodes, node):
        name = nodes[node]['attr']['id']
        mtx_child = [i for i in nodes[node]['children'] if nodes[i]['node_type'] == 'TRANSFORM'][0]
        f.seek(nodes[mtx_child]['start'] + 4)
        matrix = list(struct.unpack(">16f", f.read(64)))
        child_nodes = [i for i in nodes[node]['children']
            if 'NODE' in nodes[i]['node_type']]
        children = []
        for child in child_nodes:
            if 'dds-node' in nodes[child]['attr']['id'] and omit_dds_nodes == True:
                continue
            children.append(read_skel_node(nodes, child))
        return ({'name': name, 'matrix': matrix, 'children': children})
    # Recursive function to write a node list in order
    def create_hierarchy_list (node_tree_entry, node_list = []):
        current_i = len(node_list)
        new_node = {'name': node_tree_entry['name'], 'matrix': node_tree_entry['matrix']}
        node_list.append(new_node)
        if len(node_tree_entry['children']) > 0:
            node_list[current_i]['children'] = []
            for child in node_tree_entry['children']:
                child_id, node_list = create_hierarchy_list (child, node_list)
                node_list[current_i]['children'].append(child_id)
        return current_i, node_list
    root_node_libs = [i for i in range(len(nodes)) if nodes[i]['node_type'] == 'LIBRARY' and nodes[i]['attr']['type'] == 'NODE']
    hierarchy_node_list = []
    if len(root_node_libs) > 0:
        root_node = nodes[root_node_libs[0]]['children'][0] # Support single root node for now
        node_tree = read_skel_node (nodes, root_node)
        _, hierarchy_node_list = create_hierarchy_list (node_tree)
    return hierarchy_node_list

def obtain_meshes (f, nodes, omit_dds_nodes = True):
    def make_fmt(shell_fmt):
        fmt = {'stride': '0', 'topology': 'trianglelist', 'format':\
            "DXGI_FORMAT_R16_UINT", 'elements': []}
        element_id, stride = 0, 0
        semantic_index = {'TEXCOORD': 0} # Counters for multiple indicies
        elements = []
        for shell_element in shell_fmt:
                # I think order matters in this dict, so we will define the entire structure with default values
                element = {'id': '{0}'.format(element_id), 'SemanticName': '', 'SemanticIndex': '0',\
                    'Format': '', 'InputSlot': '0', 'AlignedByteOffset': str(stride),\
                    'InputSlotClass': 'per-vertex', 'InstanceDataStepRate': '0'}
                if shell_element == 'Vertex':
                    element['SemanticName'] = 'POSITION'
                    element['Format'] = 'R32G32B32_FLOAT'
                    stride += 12
                elif shell_element == 'Normal':
                    element['SemanticName'] = 'NORMAL'
                    element['Format'] = 'R32G32B32_FLOAT'
                    stride += 12
                elif shell_element == 'ST':
                    element['SemanticName'] = 'TEXCOORD'
                    element['SemanticIndex'] = str(semantic_index['TEXCOORD'])
                    element['Format'] = 'R32G32_FLOAT'
                    semantic_index['TEXCOORD'] += 1
                    stride += 8
                elif shell_element == 'SkinWeights':
                    element['SemanticName'] = 'BLENDWEIGHTS'
                    element['Format'] = 'R32G32B32A32_FLOAT'
                    stride += 16
                elif shell_element == 'SkinIndices':
                    element['SemanticName'] = 'BLENDINDICES'
                    element['Format'] = 'R8G8B8A8_UINT'
                    stride += 4
                element_id += 1
                elements.append(element)
        fmt['stride'] = str(stride)
        fmt['elements'] = elements
        return(fmt)
    def obtain_mesh_data (mesh_name):
        render_node_matches = [i for i in range(len(nodes)) if nodes[i]['node_type'] == 'RENDERDATASOURCE'
            and nodes[i]['attr']['id'] == mesh_name]
        if len(render_node_matches) > 0:
            base_node = render_node_matches[0]
            ib, vb, shell_fmt = [], [], []
            for node in nodes[base_node]['children']:
                if nodes[node]['node_type'] == 'RENDERINDEXSOURCE':
                    # Will tackle other types as we go
                    assert nodes[node]['attr']['primitive'] == 'triangles' and nodes[node]['attr']['format'] == 'ushort'
                    data_node = nodes[node]['children'][0]
                    f.seek(nodes[data_node]['start'] + 4)
                    ib = list(struct.unpack(">{}H".format(nodes[node]['attr']['count']),
                        f.read(nodes[node]['attr']['count'] * 2)))
                elif nodes[node]['node_type'] == 'RENDERSTREAM':
                    data_parent_node = [i for i in range(len(nodes)) if nodes[i]['node_type'] == 'DATABLOCK'
                        and nodes[i]['attr']['id'] == nodes[node]['attr']['dataBlock'][1:]][0]
                    data_type_node = [i for i in nodes[data_parent_node]['children'] if nodes[i]['node_type'] == 'DATABLOCKSTREAM'][0]
                    data_block_node = [i for i in nodes[data_parent_node]['children'] if nodes[i]['node_type'] == 'DATABLOCKDATA'][0]
                    type_ = nodes[data_type_node]['attr']['renderType'].split('Skinnable')[-1]
                    shell_fmt.append(type_)
                    f.seek(nodes[data_block_node]['start'] + 4)
                    if type_ in ['Vertex', 'Normal']:
                        buffer = [list(struct.unpack(">3f", f.read(12))) for _
                            in range(nodes[data_parent_node]['attr']['elementCount'])]
                    elif type_ == 'ST':
                        buffer = [list(struct.unpack(">3f", f.read(12)))[0:2] for _
                            in range(nodes[data_parent_node]['attr']['elementCount'])]
                    elif type_ == 'SkinWeights':
                        buffer = [list(struct.unpack(">4f", f.read(16))) for _
                            in range(nodes[data_parent_node]['attr']['elementCount'])]
                    elif type_ == 'SkinIndices':
                        buffer = [list(struct.unpack(">4B", f.read(4))) for _
                            in range(nodes[data_parent_node]['attr']['elementCount'])]
                    vb.append({'Buffer': buffer})
                else:
                    pass # Shouldn't be other types of blocks
            fmt = make_fmt(shell_fmt)
            return({'ib': ib, 'vb': vb, 'fmt': fmt})
    def obtain_mesh_vgmap (root_mesh_node):
        joint_nodes = [i for i in nodes[root_mesh_node]['children'] if nodes[i]['node_type'] == 'SKINJOINT']
        return {nodes[joint_nodes[i]]['attr']['joint'][1:]:i for i in range(len(joint_nodes))}
    # Inverse Bind Matrices
    def obtain_mesh_ibms (f, nodes, root_mesh_node):
        skeleton_name = nodes[root_mesh_node]['attr']['skeleton'][1:]
        skeleton_node = [i for i in range(len(nodes)) if 'id' in nodes[i]['attr'] and nodes[i]['attr']['id'] == skeleton_name][0]
        ibms = []
        for child in nodes[skeleton_node]['children']:
            f.seek(nodes[child]['start'] + 4)
            ibms.append(list(struct.unpack(">16f", f.read(64))))
        return(ibms)
    def obtain_mesh_material_name (mesh_info_node):
        return nodes[mesh_info_node]['attr']['shader'][1:]
    meshes = []
    mesh_node_matches = [i for i in range(len(nodes)) if nodes[i]['node_type'] in ['RENDERNODE','SKINNODE']]
    if len(mesh_node_matches) > 0:
        for root_mesh_node in mesh_node_matches:
            if 'dds-node' in nodes[root_mesh_node]['attr']['id'] and omit_dds_nodes == True:
                continue
            mesh = {'name': nodes[root_mesh_node]['attr']['id']}
            mesh_info_nodes = [i for i in nodes[root_mesh_node]['children'] if nodes[i]['node_type'] in ['RENDERSTREAMINSTANCE','MODIFIERNETWORKINSTANCE']]
            if len(mesh_info_nodes) > 0:
                mesh_name = nodes[mesh_info_nodes[0]]['attr']['indices'][1:]
                mesh.update(obtain_mesh_data(mesh_name))
                if nodes[root_mesh_node]['node_type'] == 'SKINNODE':
                    mesh['vgmap'] = obtain_mesh_vgmap(root_mesh_node)
                    mesh['ibms'] = obtain_mesh_ibms (f, nodes, root_mesh_node)
                mesh['material'] = obtain_mesh_material_name(mesh_info_nodes[0])
                meshes.append(mesh)
    return meshes

def get_material_info (f, nodes, material_name):
    material_node = [i for i in range(len(nodes)) if 'id' in nodes[i]['attr']
        and nodes[i]['attr']['id'] == material_name][0]
    material_group_node = [i for i in range(len(nodes)) if 'id' in nodes[i]['attr']
        and nodes[i]['attr']['id'] == nodes[material_node]['attr']['shaderGroup'][1:]][0]
    texture_asgn_nodes = [i for i in nodes[material_group_node]['children']
        if nodes[i]['node_type'] == 'SHADERINPUT' and nodes[i]['attr']['type'] == 'texture']
    if len(texture_asgn_nodes) > 0:
        texture_name = nodes[texture_asgn_nodes[0]]['attr']['texture'][1:]
        tex_node = [i for i in range(len(nodes)) if 'id' in nodes[i]['attr']
            and nodes[i]['attr']['id'] == texture_name][0]
        mat = {'name': material_name, 'texture': texture_name, 'texelFormat': nodes[tex_node]['attr']['texelFormat'],
            'wrapS': nodes[tex_node]['attr']['wrapS'], 'wrapT': nodes[tex_node]['attr']['wrapT'], 'wrapR': nodes[tex_node]['attr']['wrapR'],
            'minFilter': nodes[tex_node]['attr']['minFilter'], 'magFilter': nodes[tex_node]['attr']['magFilter']}
        return mat
    else:
        return {}

def get_materials_for_meshes (f, nodes, meshes):
    material_names = list(set([x['material'] for x in meshes]))
    return [get_material_info (f, nodes, x) for x in material_names]

def dump_binary_data (f, nodes, base_dir):
    binary_nodes = [i for i in range(len(nodes)) if nodes[i]['node_type'] == 'BINARYOBJECT']
    if len(binary_nodes) > 0:
        if not os.path.exists(base_dir + '/binary_files'):
            os.mkdir(base_dir + '/binary_files')
        for node_i in binary_nodes:
            dat_nodes = [i for i in nodes[node_i]['children'] if nodes[i]['node_type'] == 'BINARYDATA']
            if len(dat_nodes) > 0:
                f.seek(nodes[dat_nodes[0]]['start'])
                attr_size, = struct.unpack('>I', f.read(4))
                assert attr_size == 0
                bin_data = f.read(nodes[node_i]['attr']['binaryDataSize'])
                open(base_dir + '/binary_files/' + nodes[node_i]['attr']['id'], 'wb').write(bin_data)
    return

def write_dds_header (attr_data):
    if 'dxt' in attr_data['texelFormat'] or 'bc' in attr_data['texelFormat']:
        block_size = 8 if attr_data['texelFormat'] in ['dxt1'] else 16
        pitch_size = int(max(1,((attr_data['width']+3)/4)) * block_size)
    else:
        print("Panic! Usupported texture type: {}".format(attr_data['texelFormat']))
        input("Press Enter to quit.")
        return
    header = bytearray(b'DDS ')
    header.extend(struct.pack("<7I", 0x7c, 0x21007, attr_data['height'], attr_data['width'],
        pitch_size, 1, attr_data['numberMipMapLevels']))
    header.extend(struct.pack("<11I", *[0]*11)) #dwReserved1
    # DDS_PIXELFORMAT
    if 'dxt' in attr_data['texelFormat'] or 'bc' in attr_data['texelFormat']:
        header.extend(struct.pack("<2I", 0x20, 0x4))
        if attr_data['texelFormat'] in ['dxt1', 'dxt3', 'dxt5']:
            header.extend(attr_data['texelFormat'].upper().encode())
        else:
            print("Panic! Usupported texture type: {}".format(attr_data['texelFormat']))
            input("Press Enter to quit.")
            return
        header.extend(struct.pack("<5I", 0,0,0,0,0))
    dwCaps = 0x1000 + 0x400008 if attr_data['numberMipMapLevels'] > 1 else 0
    dwCaps2 = 0 # Cubemaps not supported (does Arland even use them?)
    header.extend(struct.pack("<5I", dwCaps, dwCaps2, 0, 0, 0))
    return header

def dump_textures (f, nodes, base_dir):
    texture_nodes = [i for i in range(len(nodes)) if nodes[i]['node_type'] == 'TEXTURE']
    if len(texture_nodes) > 0:
        if not os.path.exists(base_dir + '/textures'):
            os.mkdir(base_dir + '/textures')
        for node_i in texture_nodes:
            attr_data = nodes[node_i]['attr']
            meta_nodes = [i for i in nodes[node_i]['children'] if nodes[i]['node_type'] == 'TEXTUREIMAGEBLOCK']
            if len(meta_nodes) > 0:
                dat_nodes = [i for i in nodes[meta_nodes[0]]['children'] if nodes[i]['node_type'] == 'TEXTUREIMAGEBLOCKDATA']
                if len(dat_nodes) > 0:
                    f.seek(nodes[dat_nodes[0]]['start'])
                    attr_size, = struct.unpack('>I', f.read(4))
                    assert attr_size == 0
                    bin_data = f.read(nodes[meta_nodes[0]]['attr']['size'])
                    dds_header = write_dds_header(attr_data)
                    dds_filename = attr_data['id'] + ('.dds' if not attr_data['id'][-4:] == '.dds' else '')
                    open(base_dir + '/textures/' + dds_filename, 'wb').write(dds_header + bin_data)
    return

def dump_meshes (meshes, base_dir):
    if len(meshes) > 0:
        if not os.path.exists(base_dir + '/meshes'):
            os.mkdir(base_dir + '/meshes')
        material_dict = {}
        for i in range(len(meshes)):
            basename = '{0:02d}_{1}'.format(i, meshes[i]['name'])
            filename = '{0}/meshes/{1}'.format(base_dir, basename)
            write_fmt(meshes[i]['fmt'], filename + '.fmt')
            write_ib(meshes[i]['ib'], filename +  '.ib', meshes[i]['fmt'])
            write_vb(meshes[i]['vb'], filename +  '.vb', meshes[i]['fmt'])
            if 'vgmap' in meshes[i]:
                open(filename + '.vgmap', 'wb').write(json.dumps(meshes[i]['vgmap'], indent=4).encode())
            material_dict.update({basename: meshes[i]['material']})
        open(base_dir + '/meshes/mesh_info.json', 'wb').write(json.dumps(material_dict, indent=4).encode())
    return

def generate_gltf_materials(gltf_data, materials):
    # Taken from newer versions of phyreEngine, I have no idea if this is correct:
    # ['CLAMP','REPEAT','CLAMP','CLAMP','MIRROR'],
    # ['NEAREST', 'LINEAR', 'NEAREST_MIPMAP_NEAREST', 'LINEAR_MIPMAP_NEAREST', 'NEAREST_MIPMAP_LINEAR', 'LINEAR_MIPMAP_LINEAR']
    wrap_settings = [33071, 10497, 33071, 33071, 33648]
    magf_settings = [9728, 9729]
    minf_settings = [9728, 9729, 9984, 9985, 9986, 9987]
    images = sorted(list(set([x['texture'] for x in materials])))
    gltf_data['images'] = [{'uri':'textures/{}'.format(x)} for x in images]
    for i in range(len(materials)):
        material = { 'name': materials[i]['name'] }
        sampler = { 'wrapS': wrap_settings[materials[i]['wrapS']], 'wrapT': wrap_settings[materials[i]['wrapT']],
                    'magFilter': magf_settings[materials[i]['magFilter']], 'minFilter': minf_settings[materials[i]['minFilter']] }
        texture = { 'source': images.index(materials[i]['texture']), 'sampler': len(gltf_data['samplers']) }
        material['pbrMetallicRoughness']= { 'baseColorTexture' : { 'index' : len(gltf_data['textures']), 'texCoord': 0 },\
            'metallicFactor' : 0.0, 'roughnessFactor' : 1.0 }
        #material['doubleSided'] = True
        if materials[i]['texelFormat'] in ['dxt3', 'dxt5']:
            material['alphaMode'] = 'BLEND'
        else:
            material['alphaMode'] = 'MASK'
        gltf_data['samplers'].append(sampler)
        gltf_data['textures'].append(texture)
        gltf_data['materials'].append(material)
    return(gltf_data)

def convert_format_for_gltf(dxgi_format):
    dxgi_format = dxgi_format.split('DXGI_FORMAT_')[-1]
    dxgi_format_split = dxgi_format.split('_')
    if len(dxgi_format_split) == 2:
        numtype = dxgi_format_split[1]
        vec_format = re.findall("[0-9]+",dxgi_format_split[0])
        vec_bits = int(vec_format[0])
        vec_elements = len(vec_format)
        if numtype in ['FLOAT', 'UNORM', 'SNORM']:
            componentType = 5126
            componentStride = len(re.findall('[0-9]+', dxgi_format)) * 4
            dxgi_format = "".join([x+'32' for x in re.findall('[A-Z]+', dxgi_format.split('_')[0])]
                [0:componentStride//4]) + "_FLOAT"
        elif numtype == 'UINT':
            if vec_bits == 32:
                componentType = 5125
                componentStride = len(re.findall('[0-9]+', dxgi_format)) * 4
            elif vec_bits == 16:
                componentType = 5123
                componentStride = len(re.findall('[0-9]+', dxgi_format)) * 2
            elif vec_bits == 8:
                componentType = 5121
                componentStride = len(re.findall('[0-9]+', dxgi_format))
        accessor_types = ["SCALAR", "VEC2", "VEC3", "VEC4"]
        accessor_type = accessor_types[len(re.findall('[0-9]+', dxgi_format))-1]
        return({'format': dxgi_format, 'componentType': componentType,\
            'componentStride': componentStride, 'accessor_type': accessor_type})
    else:
        return(False)

def convert_fmt_for_gltf(fmt):
    new_fmt = copy.deepcopy(fmt)
    stride = 0
    new_semantics = {'BLENDWEIGHT': 'WEIGHTS', 'BLENDWEIGHTS': 'WEIGHTS', 'BLENDINDICES': 'JOINTS'}
    need_index = ['WEIGHTS', 'JOINTS', 'COLOR', 'TEXCOORD']
    for i in range(len(fmt['elements'])):
        if new_fmt['elements'][i]['SemanticName'] in new_semantics.keys():
            new_fmt['elements'][i]['SemanticName'] = new_semantics[new_fmt['elements'][i]['SemanticName']]
        new_info = convert_format_for_gltf(fmt['elements'][i]['Format'])
        new_fmt['elements'][i]['Format'] = new_info['format']
        if new_fmt['elements'][i]['SemanticName'] in need_index:
            new_fmt['elements'][i]['SemanticName'] = new_fmt['elements'][i]['SemanticName'] + '_' +\
                new_fmt['elements'][i]['SemanticIndex']
        new_fmt['elements'][i]['AlignedByteOffset'] = stride
        new_fmt['elements'][i]['componentType'] = new_info['componentType']
        new_fmt['elements'][i]['componentStride'] = new_info['componentStride']
        new_fmt['elements'][i]['accessor_type'] = new_info['accessor_type']
        stride += new_info['componentStride']
    index_fmt = convert_format_for_gltf(fmt['format'])
    new_fmt['format'] = index_fmt['format']
    new_fmt['componentType'] = index_fmt['componentType']
    new_fmt['componentStride'] = index_fmt['componentStride']
    new_fmt['accessor_type'] = index_fmt['accessor_type']
    new_fmt['stride'] = stride
    return(new_fmt)

def local_to_global_bone_indices(vgmap, gltf_nodes):
    local_node_dict = {i:list(vgmap.keys())[i] for i in range(len(vgmap.keys()))}
    global_node_dict = {}
    for key in local_node_dict:
        global_node_dict[key] = [i for i in range(len(gltf_nodes)) if gltf_nodes[i]['name'] == local_node_dict[key]][0]
    return(global_node_dict)

def convert_matrix_to_trs (matrix):
    scale = [numpy.linalg.norm(matrix[0:3]), numpy.linalg.norm(matrix[4:7]),\
        numpy.linalg.norm(matrix[8:11])]
    r_mtx = numpy.array([(matrix[0:3]/scale[0]).tolist(),\
        (matrix[4:7]/scale[1]).tolist(),\
        (matrix[8:11]/scale[2]).tolist()]) # Row-major
    # Enforce orthogonality of rotation matrix, Premelani W and Bizard P "Direction Cosine Matrix IMU: Theory" Diy Drone: Usa 1 (2009).
    if (error := numpy.dot(r_mtx[0],r_mtx[1])) != 0.0:
        vectors = [r_mtx[0]-(error/2)*r_mtx[1], r_mtx[1]-(error/2)*r_mtx[0]]
        vectors.append(numpy.cross(vectors[0], vectors[1]))
        r_mtx = numpy.array([x/numpy.linalg.norm(x) for x in vectors])
    # Adapted from Day M. "Converting a Rotation Matrix to a Quaternion." Insomniac Games (13 Jan 2015)
    if (r_mtx[2][2] < 0):
        if (r_mtx[0][0] > r_mtx[1][1]):
            t = 1 + r_mtx[0][0] - r_mtx[1][1] - r_mtx[2][2]
            q = numpy.array([t, r_mtx[0][1]+r_mtx[1][0], r_mtx[2][0]+r_mtx[0][2], r_mtx[1][2]-r_mtx[2][1]])
        else:
            t = 1 - r_mtx[0][0] + r_mtx[1][1] - r_mtx[2][2]
            q = numpy.array([r_mtx[0][1]+r_mtx[1][0], t, r_mtx[1][2]+r_mtx[2][1], r_mtx[2][0]-r_mtx[0][2]])
    else:
        if (r_mtx[0][0] < -r_mtx[1][1]):
            t = 1 - r_mtx[0][0] - r_mtx[1][1] + r_mtx[2][2]
            q = numpy.array([r_mtx[2][0]+r_mtx[0][2], r_mtx[1][2]+r_mtx[2][1], t, r_mtx[0][1]-r_mtx[1][0]])
        else:
            t = 1 + r_mtx[0][0] + r_mtx[1][1] + r_mtx[2][2]
            q = numpy.array([r_mtx[1][2]-r_mtx[2][1], r_mtx[2][0]-r_mtx[0][2], r_mtx[0][1]-r_mtx[1][0], t])
    q *= 0.5 / math.sqrt(t) #xyzw
    if numpy.any(numpy.isnan(q)): # Remove invalid quaternions with NaN (which result from invalid transformation matrices)
        q = numpy.array([0.0, 0.0, 0.0, 1.0])
    return(matrix[12:15], q.tolist(), scale) #TRS

def write_glTF(f, nodes, meshes, base_dir, write_glb = True):
    gltf_data = {}
    gltf_data['asset'] = { 'version': '2.0' }
    gltf_data['accessors'] = []
    gltf_data['bufferViews'] = []
    gltf_data['buffers'] = []
    gltf_data['meshes'] = []
    gltf_data['materials'] = []
    gltf_data['nodes'] = []
    gltf_data['samplers'] = []
    gltf_data['scenes'] = [{}]
    gltf_data['scenes'][0]['nodes'] = [0]
    gltf_data['scene'] = 0
    gltf_data['skins'] = []
    gltf_data['textures'] = []
    giant_buffer = bytes()
    buffer_view = 0
    materials = get_materials_for_meshes(f, nodes, meshes)
    gltf_data = generate_gltf_materials(gltf_data, materials)
    missing_textures = [base_dir + '/' + x['uri'] for x in gltf_data['images'] if not os.path.exists(base_dir + '/' + x['uri'])]
    if len(missing_textures) > 0:
        print("Warning:  The following textures were not found:")
        for texture in missing_textures:
            print("{}".format(texture))
    skel_struct = obtain_hierarchy_list (f, nodes)
    for i in range(len(skel_struct)):
        t,r,s = convert_matrix_to_trs(skel_struct[i]['matrix'])
        g_node = {'name': skel_struct[i]['name']}
        if 'children' in skel_struct[i]:
            g_node['children'] = skel_struct[i]['children']
        if not t == [0.0, 0.0, 0.0]:
            g_node['translation'] = t
        if not r == [0.0, 0.0, 0.0, 1.0]:
            g_node['rotation'] = r
        if not s == [1.0, 1.0, 1.0]:
            g_node['scale'] = s
        gltf_data['nodes'].append(g_node)
    material_dict = {gltf_data['materials'][i]['name']:i for i in range(len(gltf_data['materials']))}
    for i in range(len(meshes)): # Mesh
        #if len(meshes[i]['ib']) >= 3:
        if True:
            if 'vgmap' in meshes[i]:
                has_skeleton = True
            else:
                has_skeleton = False
            if has_skeleton:
                global_node_dict = local_to_global_bone_indices(meshes[i]["vgmap"], gltf_data['nodes'])
            primitives = []
            print("Processing {0}...".format(meshes[i]["name"]))
            submesh = meshes[i]
            gltf_fmt = convert_fmt_for_gltf(submesh['fmt'])
            primitive = {"attributes":{}}
            vb_stream = io.BytesIO()
            write_vb_stream(submesh['vb'], vb_stream, gltf_fmt, e='<', interleave = False)
            block_offset = len(giant_buffer)
            for element in range(len(gltf_fmt['elements'])):
                primitive["attributes"][gltf_fmt['elements'][element]['SemanticName']]\
                    = len(gltf_data['accessors'])
                gltf_data['accessors'].append({"bufferView" : len(gltf_data['bufferViews']),\
                    "componentType": gltf_fmt['elements'][element]['componentType'],\
                    "count": len(submesh['vb'][element]['Buffer']),\
                    "type": gltf_fmt['elements'][element]['accessor_type']})
                if gltf_fmt['elements'][element]['SemanticName'] == 'POSITION':
                    gltf_data['accessors'][-1]['max'] =\
                        [max([x[0] for x in submesh['vb'][element]['Buffer']]),\
                         max([x[1] for x in submesh['vb'][element]['Buffer']]),\
                         max([x[2] for x in submesh['vb'][element]['Buffer']])]
                    gltf_data['accessors'][-1]['min'] =\
                        [min([x[0] for x in submesh['vb'][element]['Buffer']]),\
                         min([x[1] for x in submesh['vb'][element]['Buffer']]),\
                         min([x[2] for x in submesh['vb'][element]['Buffer']])]
                gltf_data['bufferViews'].append({"buffer": 0,\
                    "byteOffset": block_offset,\
                    "byteLength": len(submesh['vb'][element]['Buffer']) *\
                    gltf_fmt['elements'][element]['componentStride'],\
                    "target" : 34962})
                block_offset += len(submesh['vb'][element]['Buffer']) *\
                    gltf_fmt['elements'][element]['componentStride']
            vb_stream.seek(0)
            giant_buffer += vb_stream.read()
            vb_stream.close()
            del(vb_stream)
            ib_stream = io.BytesIO()
            write_ib_stream(submesh['ib'], ib_stream, gltf_fmt, e='<')
            # IB is 16-bit so can be misaligned, unlike VB
            while (ib_stream.tell() % 4) > 0:
                ib_stream.write(b'\x00')
            primitive["indices"] = len(gltf_data['accessors'])
            gltf_data['accessors'].append({"bufferView" : len(gltf_data['bufferViews']),\
                "componentType": gltf_fmt['componentType'],\
                "count": len(submesh['ib']),\
                "type": gltf_fmt['accessor_type']})
            gltf_data['bufferViews'].append({"buffer": 0,\
                "byteOffset": len(giant_buffer),\
                "byteLength": ib_stream.tell(),\
                "target" : 34963})
            ib_stream.seek(0)
            giant_buffer += ib_stream.read()
            ib_stream.close()
            del(ib_stream)
            primitive["mode"] = 4 #TRIANGLES
            if meshes[i]['material'] in material_dict:
                primitive["material"] = material_dict[meshes[i]['material']]
            primitives.append(primitive)
            del(submesh)
            if len(primitives) > 0:
                mesh_node = [j for j in range(len(gltf_data['nodes']))
                    if gltf_data['nodes'][j]['name'] == meshes[i]['name']][0]
                gltf_data['nodes'][mesh_node]['mesh'] = len(gltf_data['meshes'])
                gltf_data['meshes'].append({"primitives": primitives, "name": meshes[i]["name"]})
                if has_skeleton:
                    inv_mtx_buffer = b''.join([struct.pack("<16f", *x) for x in meshes[i]["ibms"]])
                    gltf_data['nodes'][mesh_node]['skin'] = len(gltf_data['skins'])
                    gltf_data['skins'].append({"inverseBindMatrices": len(gltf_data['accessors']), "joints": list(global_node_dict.values())})
                    gltf_data['accessors'].append({"bufferView" : len(gltf_data['bufferViews']),\
                        "componentType": 5126,\
                        "count": len(meshes[i]["ibms"]),\
                        "type": "MAT4"})
                    gltf_data['bufferViews'].append({"buffer": 0,\
                        "byteOffset": len(giant_buffer),\
                        "byteLength": len(inv_mtx_buffer)})
                    giant_buffer += inv_mtx_buffer
                gltf_data['scenes'][0]['nodes'].append(mesh_node)
    gltf_data['buffers'].append({"byteLength": len(giant_buffer)})
    if write_glb == True:
        with open('{}/{}.glb'.format(base_dir, base_dir[:-1]), 'wb') as ff:
            jsondata = json.dumps(gltf_data).encode('utf-8')
            jsondata += b' ' * (4 - len(jsondata) % 4)
            ff.write(struct.pack('<III', 1179937895, 2, 12 + 8 + len(jsondata) + 8 + len(giant_buffer)))
            ff.write(struct.pack('<II', len(jsondata), 1313821514))
            ff.write(jsondata)
            ff.write(struct.pack('<II', len(giant_buffer), 5130562))
            ff.write(giant_buffer)
    else:
        gltf_data['buffers'][0]["uri"] = base_dir[:-1]+'.bin'
        with open('{}/{}.bin'.format(base_dir, base_dir[:-1]), 'wb') as ff:
            ff.write(giant_buffer)
        with open('{}/{}.gltf'.format(base_dir, base_dir[:-1]), 'wb') as ff:
            ff.write(json.dumps(gltf_data, indent=4).encode("utf-8"))

def unpack_pssg (pssg_filename, overwrite = False, write_glb = True):
    base_dir = pssg_filename + '_'
    if os.path.exists(base_dir) and (os.path.isdir(base_dir)) and (overwrite == False):
        if str(input(base_dir + " folder exists! Overwrite? (y/N) ")).lower()[0:1] == 'y':
            overwrite = True
    if (overwrite == True) or not os.path.exists(base_dir):
        if not os.path.exists(base_dir):
            os.mkdir(base_dir)
        with open(pssg_filename, 'rb') as f:
            nodes = parse_pssg(f)
            dump_binary_data(f, nodes, base_dir)
            dump_textures(f, nodes, base_dir)
            meshes = obtain_meshes (f, nodes)
            if len(meshes) > 0:
                write_glTF(f, nodes, meshes, base_dir, write_glb = write_glb)
            dump_meshes (meshes, base_dir)
            open(base_dir + '/pssg_contents.json', 'wb').write(json.dumps(nodes, indent = 4).encode())

if __name__ == "__main__":
    # Set current directory
    if getattr(sys, 'frozen', False):
        os.chdir(os.path.dirname(sys.executable))
    else:
        os.chdir(os.path.abspath(os.path.dirname(__file__)))

    # If argument given, attempt to export from file in argument
    if len(sys.argv) > 1:
        import argparse
        parser = argparse.ArgumentParser()
        parser.add_argument('-t', '--textformat', help="Write gltf instead of glb", action="store_false")
        parser.add_argument('-o', '--overwrite', help="Overwrite existing files", action="store_true")
        parser.add_argument('pssg_filename', help="Name of pssg file to export from (required).")
        args = parser.parse_args()
        if os.path.exists(args.pssg_filename):
            unpack_pssg(args.pssg_filename, write_glb = args.textformat, overwrite = args.overwrite)
    else:
        pssg_files = glob.glob('*.PSSG') + glob.glob('*.PSSG.gz')
        for i in range(len(pssg_files)):
            unpack_pssg(pssg_files[i])
