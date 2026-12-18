#version 440
layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;
layout(binding = 1) uniform sampler2D source;
layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    vec4 region;
    vec4 adjustments;
    float tint;
    int turns;
    float flatten;
};
void main() {
    vec2 p = region.xy + qt_TexCoord0 * region.zw;
    if (turns == 1) p = vec2(p.y, 1.0 - p.x);
    else if (turns == 2) p = vec2(1.0 - p.x, 1.0 - p.y);
    else if (turns == 3) p = vec2(1.0 - p.y, p.x);
    vec4 pixel = texture(source, p);
    vec3 rgb = pixel.a > 0.0 ? pixel.rgb / pixel.a : vec3(0.0);
    rgb += vec3(adjustments.w, -tint, -adjustments.w) * 0.25;
    float grey = dot(rgb, vec3(0.2126, 0.7152, 0.0722));
    rgb = mix(vec3(grey), rgb, 1.0 + adjustments.z);
    rgb = (rgb - 0.5) * (1.0 + adjustments.y) + 0.5 + adjustments.x;
    pixel = vec4(clamp(rgb, 0.0, 1.0) * pixel.a, pixel.a);
    pixel = mix(pixel, vec4(pixel.rgb + vec3(1.0 - pixel.a), 1.0), flatten);
    fragColor = pixel * qt_Opacity;
}
