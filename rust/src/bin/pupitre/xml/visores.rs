use super::*;

impl Equipo {
    pub(super) fn visores(&self, d: &mut Element) -> Result<(), Error> {
        let modelo = hijo(hijo(d, "video")?, "model")?;
        modelo.attributes.insert("type".into(), self.video.clone());
        if self.video != "virtio" {
            modelo.attributes.insert("vram".into(), "65536".into());
            if self.video == "qxl" {
                modelo.attributes.insert("ram".into(), "65536".into());
                modelo.attributes.insert("vgamem".into(), "32768".into());
            }
        } else if self.programa {
            modelo
                .attributes
                .insert("heads".into(), self.pantallas.to_string());
        }
        if self.sonido {
            let mut sonido = nodo("sound", &[("model", "ich9")]);
            poner(&mut sonido, nodo("codec", &[("type", "output")]));
            poner(&mut sonido, nodo("audio", &[("id", "1")]));
            poner(d, sonido);
            poner(hijo(d, "graphics")?, nodo("audio", &[("id", "1")]));
            poner(
                d,
                nodo(
                    "audio",
                    &[
                        ("id", "1"),
                        ("type", if self.programa { "spice" } else { "none" }),
                    ],
                ),
            );
        }
        if self.programa {
            let mut g = nodo("graphics", &[("type", "spice")]);
            poner(&mut g, nodo("listen", &[("type", "none")]));
            poner(&mut g, nodo("image", &[("compression", "auto_glz")]));
            poner(&mut g, nodo("streaming", &[("mode", "filter")]));
            poner(&mut g, nodo("filetransfer", &[("enable", "no")]));
            poner(d, g);
            if self.usb {
                for _ in 0..2 {
                    poner(d, nodo("redirdev", &[("bus", "usb"), ("type", "spicevmc")]));
                }
            }
        }
        Ok(())
    }

    pub(super) fn aceleracion(&self, d: &mut Element) -> Result<(), Error> {
        if let Some(ruta) = &self.grafica {
            if !ruta.starts_with("/dev/dri/renderD") || ruta[16..].parse::<u32>().is_err() {
                return Err("Este servidor no tiene una gráfica que se pueda compartir. Quita la aceleración 3D del escritorio.".into());
            }
            if self.video != "virtio" {
                return Err("La aceleración 3D necesita la pantalla de tipo Virtio.".into());
            }
            poner(
                hijo(hijo(d, "video")?, "model")?,
                nodo("acceleration", &[("accel3d", "yes")]),
            );
            let mut g = nodo("graphics", &[("type", "egl-headless")]);
            poner(&mut g, nodo("gl", &[("rendernode", ruta)]));
            poner(d, g);
        }
        Ok(())
    }
}
