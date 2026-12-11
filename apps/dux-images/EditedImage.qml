import QtQuick

ShaderEffect {
    property var source
    property vector4d region: Qt.vector4d(0, 0, 1, 1)
    property vector4d adjustments: Qt.vector4d(0, 0, 0, 0)
    property real tint: 0
    property int turns: 0
    property real flatten: 0
    fragmentShader: Qt.resolvedUrl("edits.frag.qsb")
}
