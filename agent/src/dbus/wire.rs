//! The D-Bus marshalling format: only what the tray and idle queries need.

use std::io::{self, Read};

pub const METHOD_CALL: u8 = 1;
pub const METHOD_RETURN: u8 = 2;
pub const ERROR: u8 = 3;
pub const SIGNAL: u8 = 4;
pub const NO_REPLY_EXPECTED: u8 = 1;

/// Far above anything a tray host sends.
const MAX_MESSAGE: usize = 4 << 20;
const MAX_DEPTH: u32 = 16;

#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    Byte(u8),
    Bool(bool),
    I16(i16),
    U16(u16),
    I32(i32),
    U32(u32),
    I64(i64),
    U64(u64),
    F64(f64),
    Str(String),
    Path(String),
    Sig(String),
    /// Element signature and elements; the signature types an empty array.
    Array(String, Vec<Value>),
    /// `ay`, kept as a block (icon pixels).
    Bytes(Vec<u8>),
    Struct(Vec<Value>),
    Entry(Box<Value>, Box<Value>),
    Variant(Box<Value>),
}

impl Value {
    pub fn str(text: impl Into<String>) -> Value {
        Value::Str(text.into())
    }

    pub fn variant(value: Value) -> Value {
        Value::Variant(Box::new(value))
    }

    /// `a{sv}`.
    pub fn dict<'a>(entries: impl IntoIterator<Item = (&'a str, Value)>) -> Value {
        Value::Array(
            "{sv}".into(),
            entries
                .into_iter()
                .map(|(k, v)| Value::Entry(Box::new(Value::str(k)), Box::new(Value::variant(v))))
                .collect(),
        )
    }

    pub fn as_str(&self) -> Option<&str> {
        match self {
            Value::Str(s) | Value::Path(s) | Value::Sig(s) => Some(s),
            Value::Variant(v) => v.as_str(),
            _ => None,
        }
    }

    pub fn as_i32(&self) -> Option<i32> {
        match self {
            Value::I32(v) => Some(*v),
            _ => None,
        }
    }

    pub fn items(&self) -> &[Value] {
        match self {
            Value::Array(_, items) | Value::Struct(items) => items,
            _ => &[],
        }
    }

    pub fn signature(&self) -> String {
        match self {
            Value::Byte(_) => "y".into(),
            Value::Bool(_) => "b".into(),
            Value::I16(_) => "n".into(),
            Value::U16(_) => "q".into(),
            Value::I32(_) => "i".into(),
            Value::U32(_) => "u".into(),
            Value::I64(_) => "x".into(),
            Value::U64(_) => "t".into(),
            Value::F64(_) => "d".into(),
            Value::Str(_) => "s".into(),
            Value::Path(_) => "o".into(),
            Value::Sig(_) => "g".into(),
            Value::Array(element, _) => format!("a{element}"),
            Value::Bytes(_) => "ay".into(),
            Value::Struct(fields) => {
                let inner: String = fields.iter().map(Value::signature).collect();
                format!("({inner})")
            }
            Value::Entry(k, v) => format!("{{{}{}}}", k.signature(), v.signature()),
            Value::Variant(_) => "v".into(),
        }
    }
}

fn alignment(code: u8) -> usize {
    match code {
        b'n' | b'q' => 2,
        b'b' | b'i' | b'u' | b's' | b'o' | b'a' => 4,
        b'x' | b't' | b'd' | b'(' | b'{' => 8,
        _ => 1,
    }
}

fn pad(out: &mut Vec<u8>, to: usize) {
    while out.len() % to != 0 {
        out.push(0);
    }
}

/// Little-endian; `out` must start at an 8-byte boundary of the message.
pub fn write(value: &Value, out: &mut Vec<u8>) {
    let string = |out: &mut Vec<u8>, s: &str| {
        pad(out, 4);
        out.extend((s.len() as u32).to_le_bytes());
        out.extend(s.as_bytes());
        out.push(0);
    };
    macro_rules! number {
        ($v:expr) => {{
            let bytes = $v.to_le_bytes();
            pad(out, bytes.len());
            out.extend(bytes);
        }};
    }
    match value {
        Value::Byte(v) => out.push(*v),
        Value::Bool(v) => number!(u32::from(*v)),
        Value::I16(v) => number!(v),
        Value::U16(v) => number!(v),
        Value::I32(v) => number!(v),
        Value::U32(v) => number!(v),
        Value::I64(v) => number!(v),
        Value::U64(v) => number!(v),
        Value::F64(v) => number!(v),
        Value::Str(s) | Value::Path(s) => string(out, s),
        Value::Sig(s) => {
            out.push(s.len() as u8);
            out.extend(s.as_bytes());
            out.push(0);
        }
        Value::Array(element, items) => {
            pad(out, 4);
            let length_at = out.len();
            out.extend([0; 4]);
            pad(out, alignment(element.as_bytes()[0]));
            let start = out.len();
            for item in items {
                write(item, out);
            }
            let length = (out.len() - start) as u32;
            out[length_at..length_at + 4].copy_from_slice(&length.to_le_bytes());
        }
        Value::Bytes(bytes) => {
            pad(out, 4);
            out.extend((bytes.len() as u32).to_le_bytes());
            out.extend(bytes);
        }
        Value::Struct(fields) => {
            pad(out, 8);
            for field in fields {
                write(field, out);
            }
        }
        Value::Entry(k, v) => {
            pad(out, 8);
            write(k, out);
            write(v, out);
        }
        Value::Variant(v) => {
            write(&Value::Sig(v.signature()), out);
            write(v, out);
        }
    }
}

fn bad(what: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, what.to_owned())
}

/// Length of the single complete type at the start of `signature`.
fn type_len(signature: &[u8], depth: u32) -> io::Result<usize> {
    if depth > MAX_DEPTH {
        return Err(bad("signature too deep"));
    }
    match signature.first() {
        Some(b'a') => Ok(1 + type_len(&signature[1..], depth + 1)?),
        Some(&open @ (b'(' | b'{')) => {
            let close = if open == b'(' { b')' } else { b'}' };
            let mut at = 1;
            while signature.get(at) != Some(&close) {
                at += type_len(&signature[at.min(signature.len())..], depth + 1)?;
            }
            Ok(at + 1)
        }
        Some(b')' | b'}') | None => Err(bad("broken signature")),
        Some(_) => Ok(1),
    }
}

struct Reader<'a> {
    data: &'a [u8],
    pos: usize,
    big_endian: bool,
}

impl<'a> Reader<'a> {
    fn take(&mut self, count: usize) -> io::Result<&'a [u8]> {
        let slice = self
            .data
            .get(self.pos..self.pos.saturating_add(count))
            .ok_or_else(|| bad("message too short"))?;
        self.pos += count;
        Ok(slice)
    }

    fn align(&mut self, to: usize) -> io::Result<()> {
        let padded = self.pos.div_ceil(to) * to;
        self.take(padded - self.pos).map(drop)
    }

    fn uint(&mut self, size: usize) -> io::Result<u64> {
        self.align(size)?;
        let big_endian = self.big_endian;
        let bytes = self.take(size)?;
        let fold = |acc, &b| (acc << 8) | u64::from(b);
        Ok(if big_endian {
            bytes.iter().fold(0, fold)
        } else {
            bytes.iter().rev().fold(0, fold)
        })
    }

    fn text(&mut self, length: usize) -> io::Result<String> {
        let bytes = self.take(length)?;
        self.take(1)?;
        String::from_utf8(bytes.to_vec()).map_err(|_| bad("invalid UTF-8"))
    }

    /// One value of the complete type `signature`.
    fn value(&mut self, signature: &[u8], depth: u32) -> io::Result<Value> {
        if depth > MAX_DEPTH {
            return Err(bad("value too deep"));
        }
        Ok(match signature[0] {
            b'y' => Value::Byte(self.uint(1)? as u8),
            b'b' => Value::Bool(self.uint(4)? != 0),
            b'n' => Value::I16(self.uint(2)? as i16),
            b'q' => Value::U16(self.uint(2)? as u16),
            b'i' => Value::I32(self.uint(4)? as i32),
            b'u' | b'h' => Value::U32(self.uint(4)? as u32),
            b'x' => Value::I64(self.uint(8)? as i64),
            b't' => Value::U64(self.uint(8)?),
            b'd' => Value::F64(f64::from_bits(self.uint(8)?)),
            code @ (b's' | b'o') => {
                let length = self.uint(4)? as usize;
                let text = self.text(length)?;
                if code == b's' {
                    Value::Str(text)
                } else {
                    Value::Path(text)
                }
            }
            b'g' => {
                let length = self.uint(1)? as usize;
                Value::Sig(self.text(length)?)
            }
            b'v' => {
                let length = self.uint(1)? as usize;
                let inner = self.text(length)?;
                if type_len(inner.as_bytes(), depth)? != inner.len() {
                    return Err(bad("variant holds one type"));
                }
                Value::variant(self.value(inner.as_bytes(), depth + 1)?)
            }
            b'a' => {
                let length = self.uint(4)? as usize;
                let element = &signature[1..];
                self.align(alignment(element[0]))?;
                if element == b"y" {
                    return Ok(Value::Bytes(self.take(length)?.to_vec()));
                }
                let end = self.pos.saturating_add(length);
                if end > self.data.len() {
                    return Err(bad("array too long"));
                }
                let mut items = Vec::new();
                while self.pos < end {
                    items.push(self.value(element, depth + 1)?);
                }
                Value::Array(String::from_utf8_lossy(element).into_owned(), items)
            }
            b'(' | b'{' => {
                self.align(8)?;
                let mut inner = &signature[1..signature.len() - 1];
                let mut fields = Vec::new();
                while !inner.is_empty() {
                    let length = type_len(inner, depth)?;
                    fields.push(self.value(&inner[..length], depth + 1)?);
                    inner = &inner[length..];
                }
                if signature[0] == b'(' {
                    Value::Struct(fields)
                } else {
                    let [k, v] = <[Value; 2]>::try_from(fields).map_err(|_| bad("bad entry"))?;
                    Value::Entry(Box::new(k), Box::new(v))
                }
            }
            _ => return Err(bad("unknown type")),
        })
    }

    fn values(&mut self, signature: &[u8]) -> io::Result<Vec<Value>> {
        let mut rest = signature;
        let mut values = Vec::new();
        while !rest.is_empty() {
            let length = type_len(rest, 0)?;
            values.push(self.value(&rest[..length], 0)?);
            rest = &rest[length..];
        }
        Ok(values)
    }
}

#[derive(Debug, Clone, PartialEq, Default)]
pub struct Message {
    pub kind: u8,
    pub flags: u8,
    pub serial: u32,
    pub path: Option<String>,
    pub interface: Option<String>,
    pub member: Option<String>,
    pub error_name: Option<String>,
    pub reply_serial: Option<u32>,
    pub destination: Option<String>,
    pub sender: Option<String>,
    pub body: Vec<Value>,
}

impl Message {
    pub fn call(destination: &str, path: &str, interface: &str, member: &str) -> Message {
        Message {
            kind: METHOD_CALL,
            destination: Some(destination.into()),
            path: Some(path.into()),
            interface: Some(interface.into()),
            member: Some(member.into()),
            ..Message::default()
        }
    }

    pub fn signal(path: &str, interface: &str, member: &str) -> Message {
        Message {
            kind: SIGNAL,
            path: Some(path.into()),
            interface: Some(interface.into()),
            member: Some(member.into()),
            flags: NO_REPLY_EXPECTED,
            ..Message::default()
        }
    }

    pub fn reply(&self, body: Vec<Value>) -> Message {
        Message {
            kind: METHOD_RETURN,
            reply_serial: Some(self.serial),
            destination: self.sender.clone(),
            flags: NO_REPLY_EXPECTED,
            body,
            ..Message::default()
        }
    }

    pub fn error(&self, name: &str, text: &str) -> Message {
        Message {
            kind: ERROR,
            error_name: Some(name.into()),
            body: vec![Value::str(text)],
            ..self.reply(Vec::new())
        }
    }

    pub fn with(mut self, body: Vec<Value>) -> Message {
        self.body = body;
        self
    }

    pub fn encode(&self, serial: u32) -> Vec<u8> {
        let mut body = Vec::new();
        for value in &self.body {
            write(value, &mut body);
        }
        let signature: String = self.body.iter().map(Value::signature).collect();

        let mut fields = Vec::new();
        let mut field = |code: u8, value: Value| {
            fields.push(Value::Struct(vec![
                Value::Byte(code),
                Value::variant(value),
            ]));
        };
        if let Some(v) = &self.path {
            field(1, Value::Path(v.clone()));
        }
        if let Some(v) = &self.interface {
            field(2, Value::str(v));
        }
        if let Some(v) = &self.member {
            field(3, Value::str(v));
        }
        if let Some(v) = &self.error_name {
            field(4, Value::str(v));
        }
        if let Some(v) = self.reply_serial {
            field(5, Value::U32(v));
        }
        if let Some(v) = &self.destination {
            field(6, Value::str(v));
        }
        if let Some(v) = &self.sender {
            field(7, Value::str(v));
        }
        if !signature.is_empty() {
            field(8, Value::Sig(signature));
        }

        let mut out = vec![b'l', self.kind, self.flags, 1];
        out.extend((body.len() as u32).to_le_bytes());
        out.extend(serial.to_le_bytes());
        write(&Value::Array("(yv)".into(), fields), &mut out);
        pad(&mut out, 8);
        out.extend(body);
        out
    }

    /// Read one whole message.
    pub fn read(stream: &mut impl Read) -> io::Result<Message> {
        let mut data = vec![0; 16];
        stream.read_exact(&mut data)?;
        let big_endian = match data[0] {
            b'l' => false,
            b'B' => true,
            _ => return Err(bad("unknown byte order")),
        };
        let word = |at: usize| {
            let bytes = [data[at], data[at + 1], data[at + 2], data[at + 3]];
            if big_endian {
                u32::from_be_bytes(bytes) as usize
            } else {
                u32::from_le_bytes(bytes) as usize
            }
        };
        let (body_length, fields_length) = (word(4), word(12));
        if body_length > MAX_MESSAGE || fields_length > MAX_MESSAGE {
            return Err(bad("message too large"));
        }
        let header_end = (16 + fields_length).div_ceil(8) * 8;
        data.resize(header_end + body_length, 0);
        stream.read_exact(&mut data[16..])?;

        let mut reader = Reader {
            data: &data[..16 + fields_length],
            pos: 12,
            big_endian,
        };
        let fields = reader.value(b"a(yv)", 0)?;
        let serial_reader = |at| {
            Reader {
                data: &data,
                pos: at,
                big_endian,
            }
            .uint(4)
        };
        let mut message = Message {
            kind: data[1],
            flags: data[2],
            serial: serial_reader(8)? as u32,
            ..Message::default()
        };
        let mut signature = String::new();
        for field in fields.items() {
            let [Value::Byte(code), Value::Variant(value)] = field.items() else {
                return Err(bad("bad header field"));
            };
            let text = value.as_str().map(str::to_owned);
            match code {
                1 => message.path = text,
                2 => message.interface = text,
                3 => message.member = text,
                4 => message.error_name = text,
                5 => {
                    if let Value::U32(v) = **value {
                        message.reply_serial = Some(v);
                    }
                }
                6 => message.destination = text,
                7 => message.sender = text,
                8 => signature = text.unwrap_or_default(),
                _ => {}
            }
        }
        let mut reader = Reader {
            data: &data,
            pos: header_end,
            big_endian,
        };
        message.body = reader.values(signature.as_bytes())?;
        Ok(message)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn messages_survive_a_round_trip() {
        let body = vec![
            Value::I32(-3),
            Value::str("Đổi ngay"),
            Value::dict([("enabled", Value::Bool(false)), ("x", Value::U64(u64::MAX))]),
            Value::Array(
                "(iiay)".into(),
                vec![Value::Struct(vec![
                    Value::I32(1),
                    Value::I32(1),
                    Value::Bytes(vec![255, 1, 2, 3]),
                ])],
            ),
            Value::Array("{sv}".into(), Vec::new()),
            Value::Byte(7),
            Value::F64(1.5),
        ];
        let call = Message::call("a.b", "/c", "d.e", "F").with(body.clone());
        let bytes = call.encode(42);
        let read = Message::read(&mut bytes.as_slice()).unwrap();
        assert_eq!(read.serial, 42);
        assert_eq!(read.member.as_deref(), Some("F"));
        assert_eq!(read.body, body);
    }

    #[test]
    fn reads_big_endian() {
        // A method return to serial 5 carrying uint32 258.
        let bytes: &[u8] = &[
            b'B', 2, 1, 1, 0, 0, 0, 4, 0, 0, 0, 9, 0, 0, 0, 15, //
            5, 1, b'u', 0, 0, 0, 0, 5, //
            8, 1, b'g', 0, 1, b'u', 0, 0, //
            0, 0, 1, 2,
        ];
        let message = Message::read(&mut &bytes[..]).unwrap();
        assert_eq!(message.reply_serial, Some(5));
        assert_eq!(message.body, [Value::U32(258)]);
    }

    #[test]
    fn rejects_truncated_and_hostile_input() {
        let bytes = Message::call("a.b", "/c", "d.e", "F")
            .with(vec![Value::str("hello")])
            .encode(1);
        for cut in [0, 10, 17, bytes.len() - 1] {
            assert!(Message::read(&mut &bytes[..cut]).is_err(), "cut at {cut}");
        }
        let mut huge = bytes.clone();
        huge[4..8].copy_from_slice(&u32::MAX.to_le_bytes());
        assert!(Message::read(&mut huge.as_slice()).is_err());
        assert!(type_len(&[b'a'; 100], 0).is_err());
        assert!(type_len(b"(i", 0).is_err());
    }
}
