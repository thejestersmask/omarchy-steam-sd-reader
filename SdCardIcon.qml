import QtQuick
import QtQuick.Shapes
import qs.Commons
import qs.Commons as Commons

Item {
  id: root

  property real iconSize: Style.font.icon
  readonly property real aspectRatio: 22 / 26
  property color color: Commons.Color.foreground

  implicitWidth: iconSize * aspectRatio
  implicitHeight: iconSize
  width: iconSize * aspectRatio
  height: iconSize

  // Native QtQuick.Shapes rendering of sd-card.svg with CurveRenderer so
  // edges stay razor-sharp at any DPI in both GPU and software renderers
  // without extra FBO layers.
  Shape {
    width: 22
    height: 26
    x: (root.width - width * (root.width / 22)) / 2
    y: (root.height - height * (root.height / 26)) / 2
    transform: Scale {
      xScale: root.width / 22
      yScale: root.height / 26
    }
    preferredRendererType: Shape.CurveRenderer
    layer.enabled: false

    ShapePath {
      fillColor: root.color
      strokeWidth: -1
      fillRule: ShapePath.OddEvenFill

      PathSvg {
        path: "M6.5 0H19C20.6569 0 22 1.34315 22 3V23C22 24.6569 20.6569 26 19 26H3C1.34315 26 0 24.6569 0 23V8.2C0 7.4044 0.31607 6.64129 0.87868 6.07868L4.37868 2.57868C4.94129 2.01607 5.7044 1.7 6.5 1.7V0ZM7 3V7.5H9V3H7ZM11 3V7.5H13V3H11ZM15 3V7.5H17V3H15ZM6 13.5C6 12.6716 6.6716 12 7.5 12H14.5C15.3284 12 16 12.6716 16 13.5V19.5C16 20.3284 15.3284 21 14.5 21H7.5C6.6716 21 6 20.3284 6 19.5V13.5ZM9.5 14.5V18.5L13.5 16.5L9.5 14.5Z"
      }
    }
  }
}
