#version 450

layout(set = 0, binding = 0) uniform sampler2D backbuffer;
layout(location = 0) in vec2 uv;
layout(location = 0) out vec4 pixel;

void main() {
    pixel = vec4(texture(backbuffer, uv).rgb, 1.0);
}
