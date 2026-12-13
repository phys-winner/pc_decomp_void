#version 450

layout(set = 1, binding = 0, std140) uniform FixedFragment {
    vec4 tfactor;
    uvec4 state;       // stage count, add specular, alpha function, alpha reference
    uvec4 color[8];    // op, arg 1, arg 2, sampler kind
    uvec4 alpha[8];    // op, arg 1, arg 2, projective divisor component (1..4)
};

// Separate bindings keep each descriptor's view type fixed across all draws.
#define SAMPLERS(N, C) layout(set = 2, binding = N) uniform sampler2D tex2d##N; \
                      layout(set = 2, binding = C) uniform samplerCube texcube##N
SAMPLERS(0, 8);  SAMPLERS(1, 9);  SAMPLERS(2, 10); SAMPLERS(3, 11);
SAMPLERS(4, 12); SAMPLERS(5, 13); SAMPLERS(6, 14); SAMPLERS(7, 15);
#define SAMPLE(N) case N: return kind == 1u ? texture(texcube##N, tc.xyz) : texture(tex2d##N, tc.xy)
vec4 sample_stage(int stage, uint kind, vec4 tc) {
    if (kind > 1u) return vec4(0.0, 0.0, 0.0, 1.0);
    switch (stage) {
        SAMPLE(0); SAMPLE(1); SAMPLE(2); SAMPLE(3);
        SAMPLE(4); SAMPLE(5); SAMPLE(6); SAMPLE(7);
    }
    return vec4(0.0);
}

// AVAILABLE is the subset of varyings written by the paired vertex shader.
#if AVAILABLE & 1
layout(location = 16) in vec4 in_diffuse;
#else
const vec4 in_diffuse = vec4(1.0);
#endif
#if AVAILABLE & 2
layout(location = 17) in vec4 in_specular;
#else
const vec4 in_specular = vec4(0.0);
#endif
#define TEXCOORD(N) layout(location = N) in vec4 tc##N
#define EMPTY_TC(N) const vec4 tc##N = vec4(0.0, 0.0, 0.0, 1.0)
#if AVAILABLE & 4
TEXCOORD(0);
#else
EMPTY_TC(0);
#endif
#if AVAILABLE & 8
TEXCOORD(1);
#else
EMPTY_TC(1);
#endif
#if AVAILABLE & 16
TEXCOORD(2);
#else
EMPTY_TC(2);
#endif
#if AVAILABLE & 32
TEXCOORD(3);
#else
EMPTY_TC(3);
#endif
#if AVAILABLE & 64
TEXCOORD(4);
#else
EMPTY_TC(4);
#endif
#if AVAILABLE & 128
TEXCOORD(5);
#else
EMPTY_TC(5);
#endif
#if AVAILABLE & 256
TEXCOORD(6);
#else
EMPTY_TC(6);
#endif
#if AVAILABLE & 512
TEXCOORD(7);
#else
EMPTY_TC(7);
#endif

layout(location = 0) out vec4 out_color;

vec4 argument(uint arg, vec4 current, vec4 texel) {
    vec4 v;
    switch (arg & 15u) {
        case 0u: v = in_diffuse; break;
        case 2u: v = texel; break;
        case 3u: v = tfactor; break;
        case 4u: v = in_specular; break;
        case 5u: v = vec4(0.0); break;
        default: v = current; break;
    }
    if ((arg & 32u) != 0u) v = vec4(v.a);
    return (arg & 16u) != 0u ? vec4(1.0) - v : v;
}

vec4 combine(uint op, vec4 a, vec4 b, vec4 current, vec4 texel) {
    switch (op) {
        case 1u: return current;
        case 2u: return a;
        case 3u: return b;
        case 5u: return a * b * 2.0;
        case 6u: return a * b * 4.0;
        case 7u: return a + b;
        case 8u: return a + b - 0.5;
        case 9u: return (a + b - 0.5) * 2.0;
        case 10u: return a - b;
        case 11u: return a + b * (vec4(1.0) - a);
        case 12u: return mix(b, a, in_diffuse.a);
        case 13u: return mix(b, a, texel.a);
        case 14u: return mix(b, a, tfactor.a);
        case 15u: return a + b * (1.0 - texel.a);
        case 16u: return mix(b, a, current.a);
        case 18u: return a + a.a * b;
        case 19u: return vec4((a * b).rgb, a.a + b.a);
        case 20u: return a + (1.0 - a.a) * b;
        case 21u: return vec4(((vec4(1.0) - a) * b).rgb, a.a + b.a);
        case 24u: return vec4(clamp(dot(a.rgb - 0.5, b.rgb - 0.5) * 4.0, 0.0, 1.0));
        default: return a * b;
    }
}

bool alpha_passes(uint func, uint ref, float alpha_value) {
    uint a = uint(floor(clamp(alpha_value, 0.0, 1.0) * 255.0 + 0.5));
    switch (func) {
        case 1u: return false;
        case 2u: return a < ref;
        case 3u: return a == ref;
        case 4u: return a <= ref;
        case 5u: return a > ref;
        case 6u: return a != ref;
        case 7u: return a >= ref;
        default: return true;
    }
}

void main() {
    vec4 coords[8] = vec4[8](tc0, tc1, tc2, tc3, tc4, tc5, tc6, tc7);
    vec4 current = in_diffuse;
    for (int i = 0; i < int(state.x); ++i) {
        uvec4 c = color[i], a = alpha[i];
        vec4 tc = coords[i];
        if (a.w != 0u) tc.xyz /= tc[a.w - 1u];
        vec4 t = sample_stage(i, c.w, tc);
        vec3 rgb = combine(c.x, argument(c.y, current, t), argument(c.z, current, t), current, t).rgb;
        float av = combine(a.x, argument(a.y, current, t), argument(a.z, current, t), current, t).a;
        current = clamp(vec4(rgb, av), 0.0, 1.0);
    }
    if (state.y != 0u) current.rgb = clamp(current.rgb + in_specular.rgb, 0.0, 1.0);
    if (!alpha_passes(state.z, state.w, current.a)) discard;
    out_color = current;
}
