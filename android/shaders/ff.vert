#version 450

layout(set = 0, binding = 0, std140) uniform FixedVertex {
    mat4 wvp;
    mat4 world_view;
    vec4 viewport;
    vec4 half_pixel;
    vec4 material[4];
    vec4 ambient;
    vec4 light_dir[8];
    vec4 light_diffuse[8];
    mat4 tex_matrix[8];
    uvec4 texcoord[8];  // set, generation mode, transform flags, source width
    uvec4 state;        // vertex inputs, lighting, light count, diffuse from vertex
};

layout(location = 0) in vec4 in_position;
layout(location = 1) in vec3 in_normal;
layout(location = 2) in vec4 in_diffuse;
layout(location = 3) in vec4 in_specular;
layout(location = 4) in vec4 in_texcoord[8];
layout(location = 0) out vec4 tc0;
layout(location = 1) out vec4 tc1;
layout(location = 2) out vec4 tc2;
layout(location = 3) out vec4 tc3;
layout(location = 4) out vec4 tc4;
layout(location = 5) out vec4 tc5;
layout(location = 6) out vec4 tc6;
layout(location = 7) out vec4 tc7;
layout(location = 16) out vec4 out_diffuse;
layout(location = 17) out vec4 out_specular;

void main() {
    bool post = (state.x & 2u) != 0u;
    bool normal = (state.x & 4u) != 0u;
    if (post) {
        float w = in_position.w != 0.0 ? 1.0 / in_position.w : 1.0;
        vec2 screen = (in_position.xy - viewport.xy) / viewport.zw;
        gl_Position = vec4(screen * 2.0 - 1.0, in_position.z, 1.0) * w;
    } else {
        gl_Position = wvp * vec4(in_position.xyz, 1.0);
        gl_Position.y = -gl_Position.y;
    }
    gl_Position.xy += half_pixel.xy * gl_Position.w;
    gl_PointSize = 1.0;

    vec3 ec_pos = (world_view * vec4(in_position.xyz, 1.0)).xyz;
    vec3 ec_normal = normal ? normalize((world_view * vec4(in_normal, 0.0)).xyz) : vec3(0.0);
    out_diffuse = (state.x & 8u) != 0u ? in_diffuse : vec4(1.0);
    out_specular = (state.x & 16u) != 0u ? in_specular : vec4(0.0);
    if (state.y != 0u) {
        vec4 md = state.w != 0u ? out_diffuse : material[0];
        vec4 lit = material[3] + ambient * material[1];
        if (normal) {
            for (uint i = 0; i < state.z; ++i)
                lit += light_diffuse[i] * md * max(0.0, dot(ec_normal, -light_dir[i].xyz));
        }
        lit.a = md.a;
        out_diffuse = clamp(lit, 0.0, 1.0);
        out_specular = vec4(0.0);
    }

    vec4 coords[8];
    for (int i = 0; i < 8; ++i) {
        uvec4 tc = texcoord[i];
        vec4 coord = vec4(0.0, 0.0, 0.0, 1.0);
        switch (tc.y) {
            case 1u: coord = vec4(ec_normal, 1.0); break;
            case 2u: coord = vec4(ec_pos, 1.0); break;
            case 3u: coord = vec4(reflect(normalize(ec_pos), ec_normal), 1.0); break;
            case 4u: {
                vec3 r = reflect(normalize(ec_pos), ec_normal);
                float m = 2.0 * length(r + vec3(0.0, 0.0, 1.0));
                coord = vec4(r.xy / m + 0.5, 0.0, 1.0);
                break;
            }
            default:
                if (tc.w != 0u) {
                    coord = in_texcoord[tc.x];
                    if (tc.z != 0u && tc.w < 4u) {
                        coord.w = 0.0;
                        coord[tc.w] = 1.0;
                    }
                }
                break;
        }
        coords[i] = tc.z != 0u && tc.y != 4u ? tex_matrix[i] * coord : coord;
    }
    tc0 = coords[0]; tc1 = coords[1]; tc2 = coords[2]; tc3 = coords[3];
    tc4 = coords[4]; tc5 = coords[5]; tc6 = coords[6]; tc7 = coords[7];
}
